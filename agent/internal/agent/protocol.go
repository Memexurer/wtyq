package agent

import (
	"bufio"
	"encoding/binary"
	"encoding/json"
	"errors"
	"io"
	"sync"
)

const (
	magic      = "DRAC"
	version    = 1
	maxPayload = 8 << 20
	request    = 1
	response   = 2
	dataFrame  = 3
	stdout     = 4
	stderr     = 5
)

type frame struct {
	kind    byte
	flags   uint16
	id      uint64
	payload []byte
}

type protocol struct {
	reader io.Reader
	writer *bufio.Writer
	mu     sync.Mutex
}

func newProtocol(stream io.ReadWriter) *protocol {
	return &protocol{reader: stream, writer: bufio.NewWriter(stream)}
}

func (p *protocol) read() (frame, error) {
	var header [20]byte
	if _, err := io.ReadFull(p.reader, header[:]); err != nil {
		return frame{}, err
	}
	if string(header[:4]) != magic || header[4] != version {
		return frame{}, errors.New("invalid frame header")
	}
	length := binary.BigEndian.Uint32(header[16:20])
	if length > maxPayload {
		return frame{}, errors.New("frame payload exceeds limit")
	}
	payload := make([]byte, length)
	_, err := io.ReadFull(p.reader, payload)
	return frame{kind: header[5], flags: binary.BigEndian.Uint16(header[6:8]), id: binary.BigEndian.Uint64(header[8:16]), payload: payload}, err
}

func (p *protocol) send(kind byte, flags uint16, id uint64, payload []byte) error {
	if len(payload) > maxPayload {
		return errors.New("frame payload exceeds limit")
	}
	var header [20]byte
	copy(header[:4], magic)
	header[4] = version
	header[5] = kind
	binary.BigEndian.PutUint16(header[6:8], flags)
	binary.BigEndian.PutUint64(header[8:16], id)
	binary.BigEndian.PutUint32(header[16:20], uint32(len(payload)))
	p.mu.Lock()
	defer p.mu.Unlock()
	if _, err := p.writer.Write(header[:]); err != nil {
		return err
	}
	if _, err := p.writer.Write(payload); err != nil {
		return err
	}
	return p.writer.Flush()
}

func (p *protocol) sendJSON(id uint64, value any) error {
	payload, err := json.Marshal(value)
	if err != nil {
		return err
	}
	return p.send(response, 0, id, payload)
}
