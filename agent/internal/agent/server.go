package agent

import (
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"os"
	"sync"
)

const requestFrame = request

type requestMessage struct {
	Op        string         `json:"op"`
	Token     string         `json:"token,omitempty"`
	Context   uint64         `json:"context,omitempty"`
	Argv      []string       `json:"argv,omitempty"`
	PublicKey string         `json:"public_key,omitempty"`
	Wrappers  [][]string     `json:"wrappers,omitempty"`
	Path      string         `json:"path,omitempty"`
	Source    string         `json:"source,omitempty"`
	Dest      string         `json:"destination,omitempty"`
	Mode      uint32         `json:"mode,omitempty"`
	Metadata  map[string]any `json:"metadata,omitempty"`
	Stream    uint64         `json:"stream,omitempty"`
}

type server struct {
	conn               net.Conn
	protocol           *protocol
	contexts           map[uint64]*executionContext
	streams            map[uint64]*childBridge
	interactiveStreams map[uint64]*interactiveStream
	interactiveBridges map[uint64]*childBridge
	mu                 sync.Mutex
	nextCtx            uint64
	token              string
	agent              []byte
}

func Run(socketPath, token string) error {
	conn, err := net.Dial("unix", socketPath)
	if err != nil {
		return err
	}
	_ = os.Remove(socketPath)
	return run(conn, token)
}

func RunStdio(token string) error {
	conn, err := net.FileConn(os.Stdin)
	if err != nil {
		return err
	}
	return run(conn, token)
}

func run(conn net.Conn, token string) error {
	agentBinary, err := os.ReadFile("/proc/self/exe")
	if err != nil {
		conn.Close()
		return err
	}
	server := &server{
		conn: conn, protocol: newProtocol(conn), token: token, agent: agentBinary, nextCtx: 1,
		contexts: map[uint64]*executionContext{0: newExecutionContext(nil)}, streams: make(map[uint64]*childBridge), interactiveStreams: make(map[uint64]*interactiveStream), interactiveBridges: make(map[uint64]*childBridge),
	}
	defer server.close()
	return server.serve()
}

func (s *server) serve() error {
	for {
		frame, err := s.protocol.read()
		if errors.Is(err, io.EOF) {
			return nil
		}
		if err != nil {
			return err
		}
		if frame.kind == dataFrame {
			if s.writeInteractive(frame) {
				continue
			}
			if s.forwardData(frame) {
				continue
			}
			if err := s.writeData(frame); err != nil {
				s.sendError(frame.id, err)
			}
			continue
		}
		if frame.kind != request {
			return fmt.Errorf("unexpected frame kind %d", frame.kind)
		}
		var request requestMessage
		if err := json.Unmarshal(frame.payload, &request); err != nil {
			s.sendError(frame.id, err)
			continue
		}
		go s.handle(frame.id, request)
	}
}

func (s *server) handle(id uint64, request requestMessage) {
	if request.Op == "hello" {
		if request.Token != s.token {
			s.sendError(id, errors.New("authentication failed"))
			return
		}
		s.ok(id, map[string]any{"version": version, "max_frame": maxPayload})
		return
	}
	context, err := s.context(request.Context)
	if err != nil {
		s.sendError(id, err)
		return
	}
	if context.bridge != nil {
		if request.Op == "close_context" && context.root {
			s.mu.Lock()
			delete(s.contexts, request.Context)
			s.mu.Unlock()
			context.close()
			s.ok(id, nil)
			return
		}
		payload, err := json.Marshal(request)
		if err != nil {
			s.sendError(id, err)
			return
		}
		if request.Op == "open_write" {
			s.mu.Lock()
			s.streams[id] = context.bridge
			s.mu.Unlock()
		}
		if request.Op == "interactive" {
			s.mu.Lock()
			s.interactiveBridges[id] = context.bridge
			s.mu.Unlock()
		}
		if request.Op == "commit" || request.Op == "abort" {
			s.mu.Lock()
			delete(s.streams, request.Stream)
			s.mu.Unlock()
		}
		operation := request.Op
		if request.Op == "close_context" {
			operation += ":" + fmt.Sprint(request.Context)
		}
		if err := context.bridge.forward(frame{kind: requestFrame, id: id, payload: payload}, context.context, operation); err != nil {
			s.sendError(id, err)
		}
		return
	}
	switch request.Op {
	case "run":
		s.run(id, context, request.Argv)
		return
	case "interactive":
		s.interactive(id, context, request.Argv, request.PublicKey)
		return
	case "open_context":
		s.openContext(id, context, request.Wrappers)
		return
	case "close_context":
		s.closeContext(id, request.Context)
		return
	case "stat":
		s.stat(id, request.Path)
		return
	case "scandir":
		s.scandir(id, request.Path)
		return
	case "mkdir":
		err = os.Mkdir(request.Path, os.FileMode(request.Mode))
	case "remove":
		err = os.Remove(request.Path)
	case "rename":
		err = os.Rename(request.Source, request.Dest)
	case "readlink":
		value, readErr := os.Readlink(request.Path)
		if readErr != nil {
			err = readErr
		} else {
			s.ok(id, value)
			return
		}
	case "symlink":
		err = os.Symlink(request.Source, request.Dest)
	case "open_read":
		s.openRead(id, request.Path)
		return
	case "open_write":
		s.openWrite(id, context, request.Path)
		return
	case "commit":
		s.commit(id, context, request.Stream)
		return
	case "abort":
		s.abort(id, context, request.Stream)
		return
	default:
		err = fmt.Errorf("unknown operation %q", request.Op)
	}
	if err != nil {
		s.sendError(id, err)
	} else {
		s.ok(id, nil)
	}
}
func (s *server) forwardData(frame frame) bool {
	s.mu.Lock()
	bridge := s.streams[frame.id]
	if interactive := s.interactiveBridges[frame.id]; interactive != nil {
		bridge = interactive
		if len(frame.payload) == 0 {
			delete(s.interactiveBridges, frame.id)
		}
	}
	s.mu.Unlock()
	if bridge == nil {
		return false
	}
	if err := bridge.forward(frame, 0, ""); err != nil {
		s.sendError(frame.id, err)
	}
	return true
}

func (s *server) context(id uint64) (*executionContext, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	context := s.contexts[id]
	if context == nil {
		return nil, fmt.Errorf("unknown context %d", id)
	}
	return context, nil
}

func (s *server) ok(id uint64, value any) {
	if err := s.protocol.sendJSON(id, map[string]any{"ok": true, "value": value}); err != nil {
		fmt.Fprintln(os.Stderr, err)
	}
}
func (s *server) sendError(id uint64, err error) {
	if sendErr := s.protocol.sendJSON(id, map[string]any{"ok": false, "error": err.Error()}); sendErr != nil {
		fmt.Fprintln(os.Stderr, sendErr)
	}
}
func (s *server) close() {
	s.mu.Lock()
	defer s.mu.Unlock()
	for _, stream := range s.interactiveStreams {
		stream.conn.Close()
	}
	for _, context := range s.contexts {
		context.close()
	}
	s.conn.Close()
}
