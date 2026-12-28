#!/bin/bash
# Approved sample script: prints its arguments and where it runs.
echo "hello from an approved script"
for a in "$@"; do echo "argument: $a"; done
