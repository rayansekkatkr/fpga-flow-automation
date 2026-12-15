PY      ?= python3
CONFIG  ?= project.yaml

.PHONY: help install validate generate sim build analyze test demo ci clean

help:            ## list targets
	@grep -E '^[a-z]+:.*##' $(MAKEFILE_LIST) | sed 's/:.*## /\t/'

install:         ## install Python dependencies
	$(PY) -m pip install -r requirements.txt

validate:        ## check project.yaml
	$(PY) -m fpga_flow validate $(CONFIG)

generate:        ## generate Vivado Tcl, XDC, Yosys script
	$(PY) -m fpga_flow generate $(CONFIG)

sim:             ## run the testbench (Icarus Verilog)
	$(PY) -m fpga_flow sim $(CONFIG)

build:           ## synthesize with Yosys and apply quality gates
	$(PY) -m fpga_flow build $(CONFIG) $(BUILD_FLAGS)

analyze:         ## re-analyze existing Yosys reports
	$(PY) -m fpga_flow analyze $(CONFIG) --tool yosys

test:            ## unit tests
	$(PY) -m pytest -q

demo:            ## whole flow end to end
	$(PY) -m fpga_flow demo $(CONFIG)

ci: BUILD_FLAGS = -s
ci: validate test generate sim build   ## what CI runs

clean:           ## remove build outputs
	rm -rf build .pytest_cache
