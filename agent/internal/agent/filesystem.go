package agent

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"hash"
	"io"
	"os"
	"path/filepath"
	"sort"
)

type writeState struct {
	file *os.File
	temp string
	dest string
	hash hash.Hash
}

func fileInfo(path string, info os.FileInfo) map[string]any {
	kind := "file"
	if info.IsDir() {
		kind = "directory"
	} else if info.Mode()&os.ModeSymlink != 0 {
		kind = "symlink"
	} else if !info.Mode().IsRegular() {
		kind = "other"
	}
	return map[string]any{"path": path, "name": info.Name(), "kind": kind, "size": info.Size(), "modified_ns": info.ModTime().UnixNano(), "mode": uint32(info.Mode().Perm())}
}

func (s *server) stat(id uint64, path string) {
	info, err := os.Lstat(path)
	if err != nil {
		s.sendError(id, err)
		return
	}
	s.ok(id, fileInfo(path, info))
}

func (s *server) scandir(id uint64, path string) {
	entries, err := os.ReadDir(path)
	if err != nil {
		s.sendError(id, err)
		return
	}
	sort.Slice(entries, func(i, j int) bool { return entries[i].Name() < entries[j].Name() })
	values := make([]map[string]any, 0, len(entries))
	for _, entry := range entries {
		info, err := entry.Info()
		if err != nil {
			s.sendError(id, err)
			return
		}
		values = append(values, fileInfo(filepath.Join(path, entry.Name()), info))
	}
	s.ok(id, values)
}

func (s *server) openRead(id uint64, path string) {
	file, err := os.Open(path)
	if err != nil {
		s.sendError(id, err)
		return
	}
	defer file.Close()
	buffer := make([]byte, 256*1024)
	for {
		count, readErr := file.Read(buffer)
		if count > 0 {
			if err := s.protocol.send(dataFrame, 0, id, buffer[:count]); err != nil {
				return
			}
		}
		if readErr == io.EOF {
			break
		}
		if readErr != nil {
			s.sendError(id, readErr)
			return
		}
	}
	s.ok(id, nil)
}

func (s *server) openWrite(id uint64, context *executionContext, path string) {
	file, err := os.CreateTemp(filepath.Dir(path), ".dracula-*")
	if err != nil {
		s.sendError(id, err)
		return
	}
	context.mu.Lock()
	context.writes[id] = &writeState{file: file, temp: file.Name(), dest: path, hash: sha256.New()}
	context.mu.Unlock()
	s.ok(id, nil)
}

func (s *server) writeData(frame frame) error {
	s.mu.Lock()
	contexts := make([]*executionContext, 0, len(s.contexts))
	for _, context := range s.contexts {
		contexts = append(contexts, context)
	}
	s.mu.Unlock()
	for _, context := range contexts {
		context.mu.Lock()
		state := context.writes[frame.id]
		if state != nil {
			_, err := state.file.Write(frame.payload)
			if err == nil {
				state.hash.Write(frame.payload)
			}
			context.mu.Unlock()
			return err
		}
		context.mu.Unlock()
	}
	return fmt.Errorf("unknown write stream %d", frame.id)
}

func (c *executionContext) takeWrite(id uint64) *writeState {
	c.mu.Lock()
	defer c.mu.Unlock()
	state := c.writes[id]
	delete(c.writes, id)
	return state
}

func (s *server) commit(id uint64, context *executionContext, stream uint64) {
	state := context.takeWrite(stream)
	if state == nil {
		s.sendError(id, errors.New("unknown write"))
		return
	}
	if err := state.file.Sync(); err != nil {
		state.discard()
		s.sendError(id, err)
		return
	}
	if err := state.file.Close(); err != nil {
		os.Remove(state.temp)
		s.sendError(id, err)
		return
	}
	if err := os.Rename(state.temp, state.dest); err != nil {
		os.Remove(state.temp)
		s.sendError(id, err)
		return
	}
	s.ok(id, map[string]any{"digest": hex.EncodeToString(state.hash.Sum(nil))})
}

func (s *server) abort(id uint64, context *executionContext, stream uint64) {
	if state := context.takeWrite(stream); state != nil {
		state.discard()
	}
	s.ok(id, nil)
}

func (s *writeState) discard() {
	s.file.Close()
	os.Remove(s.temp)
}

func (c *executionContext) close() {
	if c.bridge != nil {
		c.bridge.closeBridge()
		return
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	for id, state := range c.writes {
		state.discard()
		delete(c.writes, id)
	}
}
