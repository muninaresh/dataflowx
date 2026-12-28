// GENERATED from samples/m41_*.json and samples/m47_shell_python_integration_test.json: a test keeps both in step.
export const WORKFLOW_TEMPLATES = {
 "blank": {
  "label": "Blank (Start and End)",
  "spec": {
   "workflow_version": "1.0",
   "description": "",
   "parameters": [],
   "variables": [],
   "nodes": [
    {
     "id": "start",
     "type": "start",
     "name": "Start",
     "config": {}
    },
    {
     "id": "finish",
     "type": "end",
     "name": "End",
     "config": {}
    }
   ],
   "edges": [
    {
     "from": "start",
     "port": "out",
     "to": "finish"
    }
   ],
   "layout": {
    "start": {
     "x": 40,
     "y": 120
    },
    "finish": {
     "x": 520,
     "y": 120
    }
   }
  }
 },
 "integration": {
  "label": "Sample: M41 Orchestration Integration Test",
  "spec": {
   "workflow_version": "1.0",
   "description": "Exercises the orchestration components with deterministic data. Expected: succeeded with warnings (one handled error).",
   "parameters": [
    {
     "name": "order_total",
     "type": "decimal",
     "default": "1500"
    },
    {
     "name": "priority",
     "type": "string",
     "default": "high"
    }
   ],
   "variables": [
    {
     "name": "audit_label",
     "type": "string",
     "default": ""
    },
    {
     "name": "route",
     "type": "string",
     "default": ""
    },
    {
     "name": "lane",
     "type": "string",
     "default": ""
    },
    {
     "name": "customer_check",
     "type": "string",
     "default": ""
    },
    {
     "name": "stock_check",
     "type": "string",
     "default": ""
    },
    {
     "name": "files_done",
     "type": "integer",
     "default": 0
    },
    {
     "name": "counter",
     "type": "integer",
     "default": 0
    },
    {
     "name": "attempts",
     "type": "integer",
     "default": 0
    },
    {
     "name": "manual_step_ran",
     "type": "boolean",
     "default": false
    },
    {
     "name": "recovered_code",
     "type": "string",
     "default": ""
    },
    {
     "name": "recovered_message",
     "type": "string",
     "default": ""
    }
   ],
   "nodes": [
    {
     "id": "start",
     "type": "start",
     "name": "Start",
     "config": {}
    },
    {
     "id": "init",
     "type": "set_variable",
     "name": "Initialize variables",
     "config": {
      "assignments": [
       {
        "name": "audit_label",
        "expression": "'M41 run ' || $execution_id"
       }
      ]
     }
    },
    {
     "id": "check_total",
     "type": "decision",
     "name": "Large order?",
     "config": {
      "condition": "$order_total > 1000"
     }
    },
    {
     "id": "bulk",
     "type": "set_variable",
     "name": "Bulk route",
     "config": {
      "assignments": [
       {
        "name": "route",
        "expression": "'bulk'"
       }
      ]
     }
    },
    {
     "id": "standard",
     "type": "set_variable",
     "name": "Standard route",
     "config": {
      "assignments": [
       {
        "name": "route",
        "expression": "'standard'"
       }
      ]
     }
    },
    {
     "id": "by_priority",
     "type": "switch",
     "name": "By priority",
     "config": {
      "expression": "$priority",
      "cases": [
       {
        "id": "high",
        "value": "high"
       },
       {
        "id": "normal",
        "value": "normal"
       }
      ]
     }
    },
    {
     "id": "lane_fast",
     "type": "set_variable",
     "name": "Fast lane",
     "config": {
      "assignments": [
       {
        "name": "lane",
        "expression": "'fast'"
       }
      ]
     }
    },
    {
     "id": "lane_normal",
     "type": "set_variable",
     "name": "Normal lane",
     "config": {
      "assignments": [
       {
        "name": "lane",
        "expression": "'normal'"
       }
      ]
     }
    },
    {
     "id": "lane_slow",
     "type": "set_variable",
     "name": "Default lane",
     "config": {
      "assignments": [
       {
        "name": "lane",
        "expression": "'slow'"
       }
      ]
     }
    },
    {
     "id": "fork",
     "type": "parallel",
     "name": "Parallel checks",
     "config": {
      "branches": 2,
      "failure_policy": "fail_fast"
     }
    },
    {
     "id": "wait_a",
     "type": "wait",
     "name": "Customer check",
     "config": {
      "duration": "2",
      "unit": "seconds"
     }
    },
    {
     "id": "done_a",
     "type": "set_variable",
     "name": "Customer OK",
     "config": {
      "assignments": [
       {
        "name": "customer_check",
        "expression": "'passed'"
       }
      ]
     }
    },
    {
     "id": "wait_b",
     "type": "wait",
     "name": "Stock check",
     "config": {
      "duration": "2",
      "unit": "seconds"
     }
    },
    {
     "id": "done_b",
     "type": "set_variable",
     "name": "Stock OK",
     "config": {
      "assignments": [
       {
        "name": "stock_check",
        "expression": "'passed'"
       }
      ]
     }
    },
    {
     "id": "join",
     "type": "merge",
     "name": "Join checks",
     "config": {
      "policy": "all",
      "on_failure": "fail"
     }
    },
    {
     "id": "pause",
     "type": "wait",
     "name": "Settle 1 second",
     "config": {
      "duration": "1",
      "unit": "seconds"
     }
    },
    {
     "id": "each_file",
     "type": "for_each",
     "name": "Each batch file",
     "config": {
      "source": "files",
      "pattern": "source_files/customer_batches/*.csv",
      "item_variable": "file",
      "index_variable": "file_index",
      "mode": "sequential",
      "max_iterations": 100
     }
    },
    {
     "id": "is_second",
     "type": "decision",
     "name": "Second file?",
     "config": {
      "condition": "$file_index = 1"
     }
    },
    {
     "id": "skip_file",
     "type": "continue",
     "name": "Continue",
     "config": {}
    },
    {
     "id": "count_file",
     "type": "set_variable",
     "name": "Count file",
     "config": {
      "assignments": [
       {
        "name": "files_done",
        "expression": "$files_done + 1"
       }
      ]
     }
    },
    {
     "id": "count_up",
     "type": "while",
     "name": "While counter < 10",
     "config": {
      "condition": "$counter < 10",
      "max_iterations": 20,
      "index_variable": "round"
     }
    },
    {
     "id": "add_one",
     "type": "set_variable",
     "name": "Add one",
     "config": {
      "assignments": [
       {
        "name": "counter",
        "expression": "$counter + 1"
       }
      ]
     }
    },
    {
     "id": "enough",
     "type": "decision",
     "name": "Counter at 3?",
     "config": {
      "condition": "$counter >= 3"
     }
    },
    {
     "id": "stop_loop",
     "type": "break",
     "name": "Break",
     "config": {}
    },
    {
     "id": "retry_loop",
     "type": "until",
     "name": "Until 2 attempts",
     "config": {
      "condition": "$attempts >= 2",
      "max_iterations": 5,
      "check": "after",
      "index_variable": "attempt_index"
     }
    },
    {
     "id": "attempt",
     "type": "set_variable",
     "name": "Count attempt",
     "config": {
      "assignments": [
       {
        "name": "attempts",
        "expression": "$attempts + 1"
       }
      ]
     }
    },
    {
     "id": "gate",
     "type": "decision",
     "name": "Skip the manual step?",
     "config": {
      "condition": "$attempts = 2"
     }
    },
    {
     "id": "go_review",
     "type": "jump",
     "name": "Go to review",
     "config": {
      "target": "review",
      "max_jumps": 1
     }
    },
    {
     "id": "manual_step",
     "type": "set_variable",
     "name": "Manual step (skipped)",
     "config": {
      "assignments": [
       {
        "name": "manual_step_ran",
        "expression": "TRUE"
       }
      ]
     }
    },
    {
     "id": "review",
     "type": "throw_error",
     "name": "Raise review error",
     "config": {
      "code": "ORDER_REVIEW",
      "message": "Order total ${order_total} needs review after ${attempts} attempts"
     }
    },
    {
     "id": "finish",
     "type": "end",
     "name": "End",
     "config": {
      "outputs": [
       "route",
       "lane",
       "customer_check",
       "stock_check",
       "files_done",
       "counter",
       "attempts",
       "manual_step_ran",
       "recovered_code",
       "recovered_message"
      ]
     }
    },
    {
     "id": "on_error",
     "type": "catch",
     "name": "Catch review error",
     "config": {
      "scope": "nodes",
      "nodes": [
       "review"
      ],
      "codes": [
       "ORDER_REVIEW"
      ],
      "recovery": "resume"
     }
    },
    {
     "id": "record",
     "type": "set_variable",
     "name": "Record the error",
     "config": {
      "assignments": [
       {
        "name": "recovered_code",
        "expression": "$error_code"
       },
       {
        "name": "recovered_message",
        "expression": "$error_message"
       }
      ]
     }
    }
   ],
   "edges": [
    {
     "from": "start",
     "port": "out",
     "to": "init"
    },
    {
     "from": "init",
     "port": "out",
     "to": "check_total"
    },
    {
     "from": "check_total",
     "port": "true",
     "to": "bulk"
    },
    {
     "from": "check_total",
     "port": "false",
     "to": "standard"
    },
    {
     "from": "bulk",
     "port": "out",
     "to": "by_priority"
    },
    {
     "from": "standard",
     "port": "out",
     "to": "by_priority"
    },
    {
     "from": "by_priority",
     "port": "high",
     "to": "lane_fast"
    },
    {
     "from": "by_priority",
     "port": "normal",
     "to": "lane_normal"
    },
    {
     "from": "by_priority",
     "port": "default",
     "to": "lane_slow"
    },
    {
     "from": "lane_fast",
     "port": "out",
     "to": "fork"
    },
    {
     "from": "lane_normal",
     "port": "out",
     "to": "fork"
    },
    {
     "from": "lane_slow",
     "port": "out",
     "to": "fork"
    },
    {
     "from": "fork",
     "port": "b1",
     "to": "wait_a"
    },
    {
     "from": "wait_a",
     "port": "out",
     "to": "done_a"
    },
    {
     "from": "fork",
     "port": "b2",
     "to": "wait_b"
    },
    {
     "from": "wait_b",
     "port": "out",
     "to": "done_b"
    },
    {
     "from": "done_a",
     "port": "out",
     "to": "join"
    },
    {
     "from": "done_b",
     "port": "out",
     "to": "join"
    },
    {
     "from": "join",
     "port": "out",
     "to": "pause"
    },
    {
     "from": "pause",
     "port": "out",
     "to": "each_file"
    },
    {
     "from": "each_file",
     "port": "body",
     "to": "is_second"
    },
    {
     "from": "is_second",
     "port": "true",
     "to": "skip_file"
    },
    {
     "from": "is_second",
     "port": "false",
     "to": "count_file"
    },
    {
     "from": "each_file",
     "port": "done",
     "to": "count_up"
    },
    {
     "from": "count_up",
     "port": "body",
     "to": "add_one"
    },
    {
     "from": "add_one",
     "port": "out",
     "to": "enough"
    },
    {
     "from": "enough",
     "port": "true",
     "to": "stop_loop"
    },
    {
     "from": "count_up",
     "port": "done",
     "to": "retry_loop"
    },
    {
     "from": "retry_loop",
     "port": "body",
     "to": "attempt"
    },
    {
     "from": "retry_loop",
     "port": "done",
     "to": "gate"
    },
    {
     "from": "gate",
     "port": "true",
     "to": "go_review"
    },
    {
     "from": "gate",
     "port": "false",
     "to": "manual_step"
    },
    {
     "from": "manual_step",
     "port": "out",
     "to": "review"
    },
    {
     "from": "review",
     "port": "out",
     "to": "finish"
    },
    {
     "from": "on_error",
     "port": "out",
     "to": "record"
    }
   ],
   "layout": {
    "start": {
     "x": 0,
     "y": 100
    },
    "init": {
     "x": 240,
     "y": 100
    },
    "check_total": {
     "x": 480,
     "y": 100
    },
    "bulk": {
     "x": 720,
     "y": 20
    },
    "standard": {
     "x": 720,
     "y": 180
    },
    "by_priority": {
     "x": 960,
     "y": 100
    },
    "lane_fast": {
     "x": 1200,
     "y": 0
    },
    "lane_normal": {
     "x": 1200,
     "y": 100
    },
    "lane_slow": {
     "x": 1200,
     "y": 200
    },
    "fork": {
     "x": 0,
     "y": 400
    },
    "wait_a": {
     "x": 240,
     "y": 330
    },
    "done_a": {
     "x": 480,
     "y": 330
    },
    "wait_b": {
     "x": 240,
     "y": 470
    },
    "done_b": {
     "x": 480,
     "y": 470
    },
    "join": {
     "x": 720,
     "y": 400
    },
    "pause": {
     "x": 960,
     "y": 400
    },
    "each_file": {
     "x": 1200,
     "y": 400
    },
    "is_second": {
     "x": 1200,
     "y": 580
    },
    "skip_file": {
     "x": 1440,
     "y": 540
    },
    "count_file": {
     "x": 1440,
     "y": 640
    },
    "count_up": {
     "x": 0,
     "y": 820
    },
    "add_one": {
     "x": 0,
     "y": 1000
    },
    "enough": {
     "x": 240,
     "y": 1000
    },
    "stop_loop": {
     "x": 480,
     "y": 1000
    },
    "retry_loop": {
     "x": 480,
     "y": 820
    },
    "attempt": {
     "x": 720,
     "y": 1000
    },
    "gate": {
     "x": 720,
     "y": 820
    },
    "go_review": {
     "x": 960,
     "y": 760
    },
    "manual_step": {
     "x": 960,
     "y": 900
    },
    "review": {
     "x": 1200,
     "y": 820
    },
    "finish": {
     "x": 1440,
     "y": 820
    },
    "on_error": {
     "x": 960,
     "y": 1080
    },
    "record": {
     "x": 1200,
     "y": 1080
    }
   }
  }
 },
 "abort": {
  "label": "Sample: M41 Abort Test",
  "spec": {
   "workflow_version": "1.0",
   "description": "Terminate / Abort while another branch is still waiting. Expected: aborted; the slow branch is cancelled.",
   "parameters": [],
   "variables": [
    {
     "name": "late",
     "type": "boolean",
     "default": false
    }
   ],
   "nodes": [
    {
     "id": "start",
     "type": "start",
     "name": "Start",
     "config": {}
    },
    {
     "id": "fork",
     "type": "parallel",
     "name": "Parallel work",
     "config": {
      "branches": 2
     }
    },
    {
     "id": "slow",
     "type": "wait",
     "name": "Slow job",
     "config": {
      "duration": "60",
      "unit": "seconds"
     }
    },
    {
     "id": "late_step",
     "type": "set_variable",
     "name": "Must not run",
     "config": {
      "assignments": [
       {
        "name": "late",
        "expression": "TRUE"
       }
      ]
     }
    },
    {
     "id": "guard",
     "type": "wait",
     "name": "Guard timer",
     "config": {
      "duration": "1",
      "unit": "seconds"
     }
    },
    {
     "id": "stop",
     "type": "terminate",
     "name": "Abort",
     "config": {
      "status": "aborted",
      "reason": "Guard condition hit in ${execution_id}"
     }
    },
    {
     "id": "check",
     "type": "decision",
     "name": "Still running?",
     "config": {
      "condition": "$late = FALSE"
     }
    },
    {
     "id": "join",
     "type": "merge",
     "name": "Join",
     "config": {
      "policy": "all"
     }
    },
    {
     "id": "finish",
     "type": "end",
     "name": "End",
     "config": {}
    }
   ],
   "edges": [
    {
     "from": "start",
     "port": "out",
     "to": "fork"
    },
    {
     "from": "fork",
     "port": "b1",
     "to": "slow"
    },
    {
     "from": "slow",
     "port": "out",
     "to": "late_step"
    },
    {
     "from": "late_step",
     "port": "out",
     "to": "join"
    },
    {
     "from": "fork",
     "port": "b2",
     "to": "guard"
    },
    {
     "from": "guard",
     "port": "out",
     "to": "check"
    },
    {
     "from": "check",
     "port": "true",
     "to": "stop"
    },
    {
     "from": "check",
     "port": "false",
     "to": "join"
    },
    {
     "from": "join",
     "port": "out",
     "to": "finish"
    }
   ],
   "layout": {
    "start": {
     "x": 0,
     "y": 100
    },
    "fork": {
     "x": 240,
     "y": 100
    },
    "slow": {
     "x": 480,
     "y": 30
    },
    "late_step": {
     "x": 720,
     "y": 30
    },
    "guard": {
     "x": 480,
     "y": 170
    },
    "stop": {
     "x": 720,
     "y": 170
    },
    "check": {
     "x": 600,
     "y": 170
    },
    "join": {
     "x": 960,
     "y": 100
    },
    "finish": {
     "x": 1200,
     "y": 100
    }
   }
  }
 },
 "failure": {
  "label": "Sample: M41 Unhandled Error Test",
  "spec": {
   "workflow_version": "1.0",
   "description": "An error nobody handles. Expected: failed with NO_STOCK; End is never reached.",
   "parameters": [
    {
     "name": "sku",
     "type": "string",
     "default": "A-100"
    }
   ],
   "variables": [],
   "nodes": [
    {
     "id": "start",
     "type": "start",
     "name": "Start",
     "config": {}
    },
    {
     "id": "boom",
     "type": "throw_error",
     "name": "Raise error",
     "config": {
      "code": "NO_STOCK",
      "message": "No stock for ${sku}"
     }
    },
    {
     "id": "finish",
     "type": "end",
     "name": "End",
     "config": {}
    }
   ],
   "edges": [
    {
     "from": "start",
     "port": "out",
     "to": "boom"
    },
    {
     "from": "boom",
     "port": "out",
     "to": "finish"
    }
   ],
   "layout": {
    "start": {
     "x": 0,
     "y": 100
    },
    "boom": {
     "x": 240,
     "y": 100
    },
    "finish": {
     "x": 480,
     "y": 100
    }
   }
  }
 },
 "script_tasks": {
  "label": "Sample: M47 Shell and Python Test",
  "spec": {
   "workflow_version": "1.0",
   "parameters": [
    {
     "name": "test_message",
     "type": "string",
     "default": "hello from WF_M47"
    },
    {
     "name": "input_value",
     "type": "integer",
     "default": 100
    }
   ],
   "variables": [
    {
     "name": "shell_status",
     "type": "string",
     "default": ""
    },
    {
     "name": "shell_exit",
     "type": "integer",
     "default": null
    },
    {
     "name": "shell_stdout",
     "type": "string",
     "default": ""
    },
    {
     "name": "py_status",
     "type": "string",
     "default": ""
    },
    {
     "name": "py_exit",
     "type": "integer",
     "default": null
    },
    {
     "name": "calculated",
     "type": "integer",
     "default": null
    },
    {
     "name": "received",
     "type": "string",
     "default": ""
    },
    {
     "name": "py_stdout",
     "type": "string",
     "default": ""
    },
    {
     "name": "py_stderr",
     "type": "string",
     "default": ""
    }
   ],
   "nodes": [
    {
     "id": "start",
     "type": "start",
     "name": "Start",
     "config": {}
    },
    {
     "id": "shell",
     "type": "shell_task",
     "name": "Shell Task",
     "config": {
      "description": "Prints the test message, the working directory and the date",
      "enabled": true,
      "environment": "standard",
      "arguments": [],
      "working_directory": "",
      "env": [],
      "env_refs": [],
      "timeout_seconds": 60,
      "retries": 0,
      "retry_interval_seconds": 5,
      "continue_on_error": false,
      "capture_stdout": true,
      "capture_stderr": true,
      "success_exit_codes": "0",
      "outputs": [
       {
        "name": "shell_status",
        "from": "status"
       },
       {
        "name": "shell_exit",
        "from": "exit_code"
       },
       {
        "name": "shell_stdout",
        "from": "stdout"
       }
      ],
      "service_account": "default",
      "priority": "normal",
      "encoding": "utf-8",
      "log_output": "always",
      "rerun_if_interrupted": false,
      "command_type": "command",
      "script_path": "",
      "command": "echo \"M47 shell task: ${test_message}\"\npwd\ndate -u"
     }
    },
    {
     "id": "python",
     "type": "python_task",
     "name": "Python Task",
     "config": {
      "description": "Doubles the input and returns a JSON result",
      "enabled": true,
      "environment": "standard",
      "arguments": [],
      "working_directory": "",
      "env": [],
      "env_refs": [],
      "timeout_seconds": 60,
      "retries": 0,
      "retry_interval_seconds": 5,
      "continue_on_error": false,
      "capture_stdout": true,
      "capture_stderr": true,
      "success_exit_codes": "0",
      "outputs": [
       {
        "name": "py_status",
        "from": "status"
       },
       {
        "name": "py_exit",
        "from": "exit_code"
       },
       {
        "name": "calculated",
        "from": "result.calculated_value"
       },
       {
        "name": "received",
        "from": "result.message"
       },
       {
        "name": "py_stdout",
        "from": "stdout"
       },
       {
        "name": "py_stderr",
        "from": "stderr"
       }
      ],
      "service_account": "default",
      "priority": "normal",
      "encoding": "utf-8",
      "log_output": "always",
      "rerun_if_interrupted": false,
      "source": "inline",
      "script_path": "",
      "interpreter": "python3",
      "code": "import json\nimport sys\nfrom datetime import datetime, timezone\n\ninput_value = int(inputs[\"input_value\"])\nmessage = inputs[\"message\"]\ncalculated = input_value * 2\n\nprint(f\"Welcome to DataFlowX. Received: {message}\")\nprint(\"diagnostic: calculation finished\", file=sys.stderr)\n\nresult = {\n    \"input_value\": input_value,\n    \"calculated_value\": calculated,\n    \"message\": message,\n    \"status\": \"SUCCESS\",\n    \"execution_time\": datetime.now(timezone.utc).isoformat(),\n}\nprint(json.dumps(result))\n",
      "requirements": [],
      "inputs": [
       {
        "name": "input_value",
        "expression": "$input_value",
        "required": true
       },
       {
        "name": "message",
        "expression": "$test_message",
        "required": true
       }
      ]
     }
    },
    {
     "id": "validate",
     "type": "decision",
     "name": "Result Validation",
     "config": {
      "condition": "$shell_status = 'succeeded' AND $shell_exit = 0 AND $py_status = 'succeeded' AND $py_exit = 0 AND $calculated = $input_value * 2 AND $received = $test_message AND CONTAINS($shell_stdout, $test_message) AND CONTAINS($py_stdout, 'Welcome') AND CONTAINS($py_stderr, 'diagnostic')"
     }
    },
    {
     "id": "finish",
     "type": "end",
     "name": "End",
     "config": {
      "outputs": [
       "shell_status",
       "py_status",
       "calculated",
       "received"
      ]
     }
    },
    {
     "id": "invalid",
     "type": "throw_error",
     "name": "Validation Failed",
     "config": {
      "code": "M47_VALIDATION_FAILED",
      "message": "shell=${shell_status} python=${py_status} value=${calculated}"
     }
    }
   ],
   "edges": [
    {
     "from": "start",
     "port": "out",
     "to": "shell"
    },
    {
     "from": "shell",
     "port": "out",
     "to": "python"
    },
    {
     "from": "python",
     "port": "out",
     "to": "validate"
    },
    {
     "from": "validate",
     "port": "true",
     "to": "finish"
    },
    {
     "from": "validate",
     "port": "false",
     "to": "invalid"
    }
   ],
   "layout": {
    "start": {
     "x": 0,
     "y": 100
    },
    "shell": {
     "x": 240,
     "y": 100
    },
    "python": {
     "x": 480,
     "y": 100
    },
    "validate": {
     "x": 720,
     "y": 100
    },
    "finish": {
     "x": 1040,
     "y": 60
    },
    "invalid": {
     "x": 1040,
     "y": 180
    }
   }
  }
 }
};
