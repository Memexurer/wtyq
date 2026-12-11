package agent

import (
	"bytes"
	"encoding/json"
	"errors"
	"os/exec"
	"sync"
	"syscall"
)

const argvMarker = "__WTYQ_ARGV__"

type executionContext struct {
	wrappers [][]string
	writes   map[uint64]*writeState
	bridge   *childBridge
	context  uint64
	root     bool
	mu       sync.Mutex
}

func newExecutionContext(wrappers [][]string) *executionContext {
	return &executionContext{wrappers: wrappers, writes: make(map[uint64]*writeState)}
}

func (c *executionContext) command(argv []string) (*exec.Cmd, error) {
	if len(argv) == 0 {
		return nil, errors.New("argv must not be empty")
	}
	full := append([]string{}, argv...)
	for i := len(c.wrappers) - 1; i >= 0; i-- {
		wrapper := c.wrappers[i]
		next := make([]string, 0, len(wrapper)+len(full))
		found := false
		for _, argument := range wrapper {
			if argument == argvMarker {
				next = append(next, full...)
				found = true
			} else {
				next = append(next, argument)
			}
		}
		if !found {
			return nil, errors.New("wrapper missing argv marker")
		}
		full = next
	}
	command := exec.Command(full[0], full[1:]...)
	command.SysProcAttr = &syscall.SysProcAttr{Setpgid: true, Pdeathsig: syscall.SIGKILL}
	return command, nil
}

func (s *server) run(id uint64, context *executionContext, argv []string) {
	command, err := context.command(argv)
	if err != nil {
		s.sendError(id, err)
		return
	}
	var output, errorOutput bytes.Buffer
	command.Stdout = &output
	command.Stderr = &errorOutput
	err = command.Run()
	code := 0
	if err != nil {
		var exit *exec.ExitError
		if errors.As(err, &exit) {
			code = exit.ExitCode()
		} else {
			s.sendError(id, err)
			return
		}
	}
	if output.Len() > 0 {
		s.protocol.send(stdout, 0, id, output.Bytes())
	}
	if errorOutput.Len() > 0 {
		s.protocol.send(stderr, 0, id, errorOutput.Bytes())
	}
	s.ok(id, map[string]any{"returncode": code})
}

func (s *server) openContext(id uint64, parent *executionContext, wrappers [][]string) {
	if parent.bridge != nil {
		payload, err := json.Marshal(requestMessage{Op: "open_context", Context: parent.context, Wrappers: wrappers})
		if err != nil {
			s.sendError(id, err)
			return
		}
		if err := parent.bridge.forward(frame{kind: request, id: id, payload: payload}, parent.context, "open_context"); err != nil {
			s.sendError(id, err)
		}
		return
	}
	all := make([][]string, 0, len(parent.wrappers)+len(wrappers))
	all = append(all, parent.wrappers...)
	for _, wrapper := range wrappers {
		if len(wrapper) == 0 {
			s.sendError(id, errors.New("empty wrapper"))
			return
		}
		all = append(all, append([]string{}, wrapper...))
	}
	bridge, err := s.launch(newExecutionContext(all))
	if err != nil {
		s.sendError(id, err)
		return
	}
	s.mu.Lock()
	contextID := s.nextCtx
	s.nextCtx++
	s.contexts[contextID] = &executionContext{bridge: bridge, context: 0, root: true}
	s.mu.Unlock()
	s.ok(id, map[string]any{"context": contextID})
}

func (s *server) closeContext(id, contextID uint64) {
	if contextID == 0 {
		s.sendError(id, errors.New("cannot close root context"))
		return
	}
	s.mu.Lock()
	context := s.contexts[contextID]
	delete(s.contexts, contextID)
	s.mu.Unlock()
	if context == nil {
		s.sendError(id, errors.New("unknown context"))
		return
	}
	context.close()
	s.ok(id, nil)
}
