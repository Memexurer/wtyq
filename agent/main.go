package main

import (
	"fmt"
	"os"

	"wtyq/agent/internal/agent"
)

func main() {
	if len(os.Args) != 3 {
		fmt.Fprintln(os.Stderr, "usage: wtyq-agent <unix-socket>|--stdio <token>")
		os.Exit(2)
	}
	var err error
	if os.Args[1] == "--stdio" {
		err = agent.RunStdio(os.Args[2])
	} else {
		err = agent.Run(os.Args[1], os.Args[2])
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
