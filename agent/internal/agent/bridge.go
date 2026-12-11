package agent

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"os"
	"os/exec"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"
)

type childBridge struct {
	server   *server
	conn     net.Conn
	process  *exec.Cmd
	protocol *protocol
	mu       sync.Mutex
	requests map[uint64]string
	close    sync.Once
}

func (s *server) launch(context *executionContext) (*childBridge, error) {
	fds, err := syscall.Socketpair(syscall.AF_UNIX, syscall.SOCK_STREAM, 0)
	if err != nil {
		return nil, err
	}
	parent := os.NewFile(uintptr(fds[0]), "wtyq-parent")
	child := os.NewFile(uintptr(fds[1]), "wtyq-child")
	command, err := context.command([]string{
		"sh", "-c",
		`d=$(mktemp "${TMPDIR:-/tmp}/wtyq-agent-XXXXXX") || exit; { dd iflag=fullblock bs=65536 count=$(( $1 / 65536 )) 2>/dev/null; dd iflag=fullblock bs=1 count=$(( $1 % 65536 )) 2>/dev/null; } >"$d" && chmod 700 "$d" && exec 3<"$d" && rm -f "$d" && exec /proc/self/fd/3 --stdio "$2"; rc=$?; rm -f "$d"; exit "$rc"`,
		"sh", strconv.Itoa(len(s.agent)), s.token,
	})
	if err != nil {
		parent.Close()
		child.Close()
		return nil, err
	}
	var diagnostics bytes.Buffer
	command.Stdin = child
	command.Stdout = child
	command.Stderr = &diagnostics
	if err := command.Start(); err != nil {
		parent.Close()
		child.Close()
		return nil, err
	}
	child.Close()
	conn, err := net.FileConn(parent)
	parent.Close()
	if err != nil {
		command.Process.Kill()
		command.Wait()
		return nil, err
	}
	if err := conn.SetDeadline(time.Now().Add(10 * time.Second)); err != nil {
		conn.Close()
		command.Process.Kill()
		command.Wait()
		return nil, err
	}
	if err := writeAll(conn, s.agent); err != nil {
		conn.Close()
		command.Process.Kill()
		command.Wait()
		return nil, fmt.Errorf("write child agent: %w: %s", err, diagnostics.String())
	}
	protocol := newProtocol(conn)
	hello, err := json.Marshal(requestMessage{Op: "hello", Token: s.token})
	if err == nil {
		err = protocol.send(request, 0, 0, hello)
	}
	var helloResponse frame
	if err == nil {
		helloResponse, err = protocol.read()
	}
	if clearErr := conn.SetDeadline(time.Time{}); err == nil {
		err = clearErr
	}
	if err != nil {
		conn.Close()
		command.Process.Kill()
		command.Wait()
		return nil, fmt.Errorf("start child agent: %w: %s", err, diagnostics.String())
	}
	var result struct {
		OK bool `json:"ok"`
	}
	if helloResponse.kind != response || helloResponse.id != 0 || json.Unmarshal(helloResponse.payload, &result) != nil || !result.OK {
		conn.Close()
		command.Process.Kill()
		command.Wait()
		return nil, fmt.Errorf("child agent rejected authentication: %s", diagnostics.String())
	}
	bridge := &childBridge{server: s, conn: conn, process: command, protocol: protocol, requests: make(map[uint64]string)}
	go bridge.read()
	return bridge, nil
}

func writeAll(writer io.Writer, data []byte) error {
	for len(data) != 0 {
		count, err := writer.Write(data)
		if err != nil {
			return err
		}
		data = data[count:]
	}
	return nil
}

func (b *childBridge) forward(frame frame, context uint64, operation string) error {
	if frame.kind == request {
		var message requestMessage
		if err := json.Unmarshal(frame.payload, &message); err != nil {
			return err
		}
		message.Context = context
		payload, err := json.Marshal(message)
		if err != nil {
			return err
		}
		frame.payload = payload
		b.mu.Lock()
		b.requests[frame.id] = operation
		b.mu.Unlock()
	}
	if err := b.protocol.send(frame.kind, frame.flags, frame.id, frame.payload); err != nil {
		b.mu.Lock()
		delete(b.requests, frame.id)
		b.mu.Unlock()
		b.server.sendError(frame.id, fmt.Errorf("child agent closed: %w", err))
		b.fail(err)
	}
	return nil
}

func (b *childBridge) read() {
	for {
		frame, err := b.protocol.read()
		if err != nil {
			b.fail(err)
			return
		}
		if frame.kind == response {
			b.mu.Lock()
			operation := b.requests[frame.id]
			delete(b.requests, frame.id)
			b.mu.Unlock()
			if err := b.server.bridgeResponse(b, frame, operation); err != nil {
				b.fail(err)
				return
			}
			continue
		}
		if err := b.server.protocol.send(frame.kind, frame.flags, frame.id, frame.payload); err != nil {
			b.fail(err)
			return
		}
	}
}

func (b *childBridge) fail(err error) {
	b.mu.Lock()
	requests := b.requests
	b.requests = make(map[uint64]string)
	b.mu.Unlock()
	b.server.mu.Lock()
	for contextID, context := range b.server.contexts {
		if context.bridge == b {
			delete(b.server.contexts, contextID)
		}
	}
	for streamID, bridge := range b.server.streams {
		if bridge == b {
			delete(b.server.streams, streamID)
		}
	}
	for requestID, bridge := range b.server.interactiveBridges {
		if bridge == b {
			delete(b.server.interactiveBridges, requestID)
		}
	}
	b.server.mu.Unlock()
	b.closeBridge()
	for requestID := range requests {
		b.server.sendError(requestID, fmt.Errorf("child agent closed: %w", err))
	}
}

func (b *childBridge) closeBridge() {
	b.close.Do(func() {
		b.conn.Close()
		if b.process.Process != nil {
			// Wrappers such as lxc-attach may leave descendants holding the
			// bridge's stdio open. command() gives each bridge its own process
			// group, so terminate the complete context rather than only its leader.
			_ = syscall.Kill(-b.process.Process.Pid, syscall.SIGKILL)
		}
		_ = b.process.Wait()
	})
}

func (s *server) bridgeResponse(bridge *childBridge, frame frame, operation string) error {
	if operation == "open_context" {
		var response struct {
			OK    bool `json:"ok"`
			Value struct {
				Context uint64 `json:"context"`
			} `json:"value"`
		}
		if err := json.Unmarshal(frame.payload, &response); err != nil {
			return err
		}
		if response.OK {
			s.mu.Lock()
			outer := s.nextCtx
			s.nextCtx++
			s.contexts[outer] = &executionContext{bridge: bridge, context: response.Value.Context}
			s.mu.Unlock()
			response.Value.Context = outer
			payload, err := json.Marshal(response)
			if err != nil {
				return err
			}
			frame.payload = payload
		}
	}
	if operation == "interactive" {
		s.mu.Lock()
		delete(s.interactiveBridges, frame.id)
		s.mu.Unlock()
	}
	if outer, found := strings.CutPrefix(operation, "close_context:"); found {
		contextID, err := strconv.ParseUint(outer, 10, 64)
		if err != nil {
			return err
		}
		s.mu.Lock()
		delete(s.contexts, contextID)
		s.mu.Unlock()
	}
	if err := s.protocol.send(frame.kind, frame.flags, frame.id, frame.payload); err != nil {
		return fmt.Errorf("forward bridge response: %w", err)
	}
	return nil
}
