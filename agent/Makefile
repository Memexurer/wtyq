ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/..)
PACKAGE := $(ROOT)/agent
OUTPUT := $(ROOT)/src/wtyq/_agent/_bin/wtyq-agent-linux
TARGETS := $(OUTPUT)-amd64 $(OUTPUT)-arm64

.PHONY: all clean

all: $(TARGETS)

$(OUTPUT)-amd64:
	mkdir -p $(dir $@)
	CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build -trimpath -o $@ $(PACKAGE)

$(OUTPUT)-arm64:
	mkdir -p $(dir $@)
	CGO_ENABLED=0 GOOS=linux GOARCH=arm64 go build -trimpath -o $@ $(PACKAGE)

clean:
	rm -f $(TARGETS)
