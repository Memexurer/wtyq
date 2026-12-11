package agent

import (
	"errors"
	"fmt"
	"net"
	"os"
	"os/exec"
	"sync"
	"syscall"

	"charm.land/ssh"
)

type interactiveStream struct {
	conn net.Conn
	mu   sync.Mutex
}

func (stream *interactiveStream) write(data []byte) error {
	stream.mu.Lock()
	defer stream.mu.Unlock()
	_, err := stream.conn.Write(data)
	return err
}

func (s *server) interactive(id uint64, context *executionContext, argv []string, authorizedKey string) {
	client, server := net.Pipe()
	stream := &interactiveStream{conn: server}
	s.mu.Lock()
	s.interactiveStreams[id] = stream
	s.mu.Unlock()
	defer func() {
		server.Close()
		s.mu.Lock()
		delete(s.interactiveStreams, id)
		s.mu.Unlock()
	}()

	publicKey, _, _, _, err := ssh.ParseAuthorizedKey([]byte(authorizedKey))
	if err != nil {
		s.sendError(id, fmt.Errorf("invalid interactive public key: %w", err))
		return
	}
	listener := &singleListener{conn: client, done: make(chan struct{})}
	var sshServer *ssh.Server
	sshServer = &ssh.Server{
		PublicKeyHandler: func(_ ssh.Context, key ssh.PublicKey) bool { return ssh.KeysEqual(key, publicKey) },
		Handler: func(session ssh.Session) {
			arguments := argv
			if requested := session.Command(); len(requested) > 0 {
				arguments = requested
			}
			command, err := context.command(arguments)
			if ptyRequest, _, ok := session.Pty(); ok {
				command.Env = append(os.Environ(), "TERM="+ptyRequest.Term, "SSH_TTY="+ptyRequest.Name())
				command.SysProcAttr = &syscall.SysProcAttr{Pdeathsig: syscall.SIGKILL}
				err = ptyRequest.Start(command, ssh.WithJobControl())
			} else {
				command.Stdin, command.Stdout, command.Stderr = session, session, session.Stderr()
				err = command.Start()
			}
			if err == nil {
				_, err = command.Process.Wait()
			}
			code := 0
			var exit *exec.ExitError
			if err != nil {
				code = 1
				if errors.As(err, &exit) {
					code = exit.ExitCode()
				}
				_, _ = fmt.Fprintln(session.Stderr(), err)
			}
			_ = session.Exit(code)
			_ = sshServer.Close()
			_ = client.Close()
		},
	}
	if err := sshServer.SetOption(ssh.AllocatePty()); err != nil {
		s.sendError(id, err)
		return
	}

	go func() { _ = sshServer.Serve(listener) }()
	if err := s.protocol.send(dataFrame, 0, id, nil); err != nil {
		return
	}
	buffer := make([]byte, 64*1024)
	for {
		count, err := server.Read(buffer)
		if count > 0 {
			if sendErr := s.protocol.send(dataFrame, 0, id, buffer[:count]); sendErr != nil {
				return
			}
		}
		if err != nil {
			break
		}
	}
	_ = listener.Close()
	s.ok(id, nil)
}

func (s *server) writeInteractive(frame frame) bool {
	s.mu.Lock()
	stream := s.interactiveStreams[frame.id]
	s.mu.Unlock()
	if stream == nil {
		return false
	}
	if len(frame.payload) == 0 {
		_ = stream.conn.Close()
	} else {
		_ = stream.write(frame.payload)
	}
	return true
}

type singleListener struct {
	conn net.Conn
	once sync.Once
	done chan struct{}
}

func (listener *singleListener) Accept() (net.Conn, error) {
	var conn net.Conn
	listener.once.Do(func() { conn = listener.conn })
	if conn != nil {
		return conn, nil
	}
	<-listener.done
	return nil, net.ErrClosed
}
func (listener *singleListener) Close() error {
	select {
	case <-listener.done:
	default:
		close(listener.done)
	}
	return nil
}
func (listener *singleListener) Addr() net.Addr { return listener.conn.LocalAddr() }
