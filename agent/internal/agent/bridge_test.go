package agent

import (
	"errors"
	"fmt"
	"net"
	"os"
	"os/exec"
	"strconv"
	"strings"
	"syscall"
	"testing"
	"time"
)

func TestCommandDiesWithAgent(t *testing.T) {
	if os.Getenv("WTYQ_TEST_PARENT_DEATH") == "1" {
		command, err := newExecutionContext(nil).command([]string{"sleep", "30"})
		if err != nil || command.Start() != nil {
			os.Exit(1)
		}
		fmt.Println(command.Process.Pid)
		os.Exit(0)
	}

	helper := exec.Command(os.Args[0], "-test.run=^TestCommandDiesWithAgent$")
	helper.Env = append(os.Environ(), "WTYQ_TEST_PARENT_DEATH=1")
	output, err := helper.Output()
	if err != nil {
		t.Fatal(err)
	}
	pid, err := strconv.Atoi(strings.TrimSpace(string(output)))
	if err != nil {
		t.Fatal(err)
	}
	deadline := time.Now().Add(2 * time.Second)
	for syscall.Kill(pid, 0) == nil && time.Now().Before(deadline) {
		time.Sleep(10 * time.Millisecond)
	}
	if err := syscall.Kill(pid, 0); !errors.Is(err, syscall.ESRCH) {
		t.Fatalf("command %d survived agent exit", pid)
	}
}

func TestCloseBridgeKillsContextProcessGroup(t *testing.T) {
	parent, child, err := socketPair()
	if err != nil {
		t.Fatal(err)
	}
	defer parent.Close()

	command := exec.Command("sh", "-c", `trap '' TERM; sh -c 'trap "" TERM; sleep 30' & wait`)
	command.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	command.Stdin = child
	command.Stdout = child
	if err := command.Start(); err != nil {
		child.Close()
		t.Fatal(err)
	}
	child.Close()

	bridge := &childBridge{conn: parent, process: command}
	done := make(chan struct{})
	go func() {
		bridge.closeBridge()
		close(done)
	}()

	select {
	case <-done:
	case <-time.After(2 * time.Second):
		t.Fatal("closeBridge waited for a descendant that retained bridge stdio")
	}
}

func socketPair() (net.Conn, *os.File, error) {
	fds, err := syscall.Socketpair(syscall.AF_UNIX, syscall.SOCK_STREAM, 0)
	if err != nil {
		return nil, nil, err
	}
	parentFile := os.NewFile(uintptr(fds[0]), "test-parent")
	child := os.NewFile(uintptr(fds[1]), "test-child")
	parent, err := net.FileConn(parentFile)
	parentFile.Close()
	if err != nil {
		child.Close()
		return nil, nil, err
	}
	return parent, child, nil
}
