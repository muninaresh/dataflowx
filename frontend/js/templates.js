// Starting points offered when creating a mapping. Generated from the files in samples/.
export const TEMPLATES = {
  blank: { label: "Blank mapping", spec: { spec_version: "1.0", nodes: [], edges: [], layout: {} } },
  csv_sample: { label: "Sample: customers CSV to filtered CSV (needs the sample files)", spec: {
  "spec_version": "1.0",
  "mapping_id": "m_customer_load",
  "parameters": [
    {
      "name": "p_status",
      "type": "string",
      "default": "ACTIVE"
    },
    {
      "name": "p_min_balance",
      "type": "decimal",
      "default": "1000"
    }
  ],
  "settings": {
    "error_policy": "reject",
    "rejects_path": "target_files/customer_rejects.csv"
  },
  "nodes": [
    {
      "id": "src_customers",
      "type": "csv_source",
      "config": {
        "path": "source_files/customers.csv",
        "schema": {
          "CUSTOMER_ID": "integer",
          "BALANCE": "decimal",
          "SIGNUP_DATE": "date"
        }
      }
    },
    {
      "id": "flt_active",
      "type": "filter",
      "config": {
        "condition": "STATUS = $p_status AND BALANCE > $p_min_balance"
      }
    },
    {
      "id": "exp_derive",
      "type": "expression",
      "config": {
        "outputs": [
          {
            "name": "NAME_UPPER",
            "expr": "UPPER(TRIM(CUSTOMER_NAME))",
            "type": "string"
          },
          {
            "name": "TIER",
            "expr": "IIF(BALANCE >= 10000, 'GOLD', 'STANDARD')"
          }
        ]
      }
    },
    {
      "id": "tgt_customers",
      "type": "csv_target",
      "config": {
        "path": "target_files/active_customers.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true,
        "fields": [
          {
            "target": "CUSTOMER_KEY",
            "source": "CUSTOMER_ID"
          },
          {
            "target": "CUSTOMER_NAME",
            "source": "NAME_UPPER"
          },
          {
            "target": "BALANCE",
            "source": "BALANCE"
          },
          {
            "target": "TIER",
            "source": "TIER"
          }
        ]
      }
    }
  ],
  "edges": [
    {
      "from": "src_customers.out",
      "to": "flt_active.in"
    },
    {
      "from": "flt_active.out",
      "to": "exp_derive.in"
    },
    {
      "from": "exp_derive.out",
      "to": "tgt_customers.in"
    }
  ],
  "layout": {
    "src_customers": {
      "x": 80,
      "y": 120
    },
    "flt_active": {
      "x": 320,
      "y": 120
    },
    "exp_derive": {
      "x": 560,
      "y": 120
    },
    "tgt_customers": {
      "x": 800,
      "y": 120
    }
  }
} },
  orders_sample: { label: "Sample: orders report with join, aggregate and sort (needs the sample files)", spec: {
  "spec_version": "1.0",
  "mapping_id": "m_orders_report",
  "settings": {
    "error_policy": "reject",
    "rejects_path": "target_files/orders_report_rejects.csv"
  },
  "nodes": [
    {
      "id": "src_orders",
      "type": "csv_source",
      "config": {
        "path": "source_files/orders.csv",
        "schema": {
          "ORDER_ID": "integer",
          "CUSTOMER_ID": "integer",
          "AMOUNT": "decimal"
        }
      }
    },
    {
      "id": "flt_paid",
      "type": "filter",
      "config": {
        "condition": "STATUS = 'PAID'"
      }
    },
    {
      "id": "src_customers",
      "type": "csv_source",
      "config": {
        "path": "source_files/customers.csv",
        "schema": {
          "CUSTOMER_ID": "integer",
          "BALANCE": "decimal",
          "SIGNUP_DATE": "date"
        }
      }
    },
    {
      "id": "join_customers",
      "type": "joiner",
      "config": {
        "join_type": "inner",
        "conditions": [
          {
            "left": "CUSTOMER_ID",
            "right": "CUSTOMER_ID"
          }
        ],
        "right_prefix": "cust_"
      }
    },
    {
      "id": "exp_name",
      "type": "expression",
      "config": {
        "ports": [
          {
            "name": "AMOUNT",
            "input": true,
            "output": true
          },
          {
            "name": "CUSTOMER_NAME",
            "input": true
          },
          {
            "name": "v_clean",
            "variable": true,
            "expr": "TRIM(CUSTOMER_NAME)"
          },
          {
            "name": "CUSTOMER",
            "output": true,
            "expr": "UPPER(v_clean)",
            "type": "string"
          }
        ]
      }
    },
    {
      "id": "agg_totals",
      "type": "aggregator",
      "config": {
        "group_by": [
          "CUSTOMER"
        ],
        "aggregates": [
          {
            "name": "TOTAL_PAID",
            "function": "sum",
            "field": "AMOUNT"
          },
          {
            "name": "ORDERS",
            "function": "count_all"
          }
        ]
      }
    },
    {
      "id": "srt_totals",
      "type": "sorter",
      "config": {
        "keys": [
          {
            "field": "TOTAL_PAID",
            "order": "desc",
            "nulls": "last"
          }
        ]
      }
    },
    {
      "id": "tgt_totals",
      "type": "csv_target",
      "config": {
        "path": "target_files/customer_totals.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    }
  ],
  "edges": [
    {
      "from": "src_orders.out",
      "to": "flt_paid.in"
    },
    {
      "from": "flt_paid.out",
      "to": "join_customers.left"
    },
    {
      "from": "src_customers.out",
      "to": "join_customers.right"
    },
    {
      "from": "join_customers.out",
      "to": "exp_name.in"
    },
    {
      "from": "exp_name.out",
      "to": "agg_totals.in"
    },
    {
      "from": "agg_totals.out",
      "to": "srt_totals.in"
    },
    {
      "from": "srt_totals.out",
      "to": "tgt_totals.in"
    }
  ],
  "layout": {
    "src_orders": {
      "x": 60,
      "y": 40
    },
    "flt_paid": {
      "x": 285,
      "y": 40
    },
    "src_customers": {
      "x": 60,
      "y": 220
    },
    "join_customers": {
      "x": 510,
      "y": 120
    },
    "exp_name": {
      "x": 735,
      "y": 120
    },
    "agg_totals": {
      "x": 960,
      "y": 120
    },
    "srt_totals": {
      "x": 1185,
      "y": 120
    },
    "tgt_totals": {
      "x": 1410,
      "y": 120
    }
  }
} },
  pg_sample: { label: "Sample: PostgreSQL demo load (needs the demo_pg connection)", spec: {
  "spec_version": "1.0",
  "mapping_id": "m_pg_customer_load",
  "parameters": [
    {
      "name": "p_status",
      "type": "string",
      "default": "ACTIVE"
    },
    {
      "name": "p_min_balance",
      "type": "decimal",
      "default": "1000"
    }
  ],
  "nodes": [
    {
      "id": "src",
      "type": "pg_source",
      "config": {
        "connection": "demo_pg",
        "object": "public.customers_src"
      }
    },
    {
      "id": "flt",
      "type": "filter",
      "config": {
        "condition": "status = $p_status AND balance > $p_min_balance"
      }
    },
    {
      "id": "exp",
      "type": "expression",
      "config": {
        "outputs": [
          {
            "name": "NAME_UP",
            "expr": "UPPER(TRIM(customer_name))"
          },
          {
            "name": "tier",
            "expr": "IIF(balance >= 10000, 'GOLD', 'STANDARD')"
          }
        ]
      }
    },
    {
      "id": "tgt",
      "type": "pg_target",
      "config": {
        "connection": "demo_pg",
        "object": "public.customers_dim",
        "strategy": "upsert",
        "keys": [
          "customer_id"
        ],
        "fields": [
          {
            "target": "customer_id",
            "source": "customer_id"
          },
          {
            "target": "customer_name",
            "source": "NAME_UP"
          },
          {
            "target": "balance",
            "source": "balance"
          },
          {
            "target": "tier",
            "source": "tier"
          }
        ]
      }
    }
  ],
  "edges": [
    {
      "from": "src.out",
      "to": "flt.in"
    },
    {
      "from": "flt.out",
      "to": "exp.in"
    },
    {
      "from": "exp.out",
      "to": "tgt.in"
    }
  ],
  "layout": {
    "src": {
      "x": 80,
      "y": 120
    },
    "flt": {
      "x": 320,
      "y": 120
    },
    "exp": {
      "x": 560,
      "y": 120
    },
    "tgt": {
      "x": 800,
      "y": 120
    }
  }
} },
  keys_sample: { label: "Sample: remove null rows, hash keys and surrogate key (needs the sample files)", spec: {
  "spec_version": "1.0",
  "mapping_id": "m_customer_keys",
  "settings": {
    "error_policy": "reject",
    "rejects_path": "target_files/customer_keys_rejects.csv"
  },
  "nodes": [
    {
      "id": "src_customers",
      "type": "csv_source",
      "config": {
        "path": "source_files/customers.csv",
        "schema": {
          "CUSTOMER_ID": "integer",
          "BALANCE": "decimal"
        }
      }
    },
    {
      "id": "rmnull_balance",
      "type": "remove_null_rows",
      "config": {
        "columns": [
          "CUSTOMER_NAME",
          "BALANCE"
        ],
        "remove_when": "any",
        "rejected_rows": "route"
      }
    },
    {
      "id": "hash_customer",
      "type": "hash_key",
      "config": {
        "output": "CUSTOMER_HASH",
        "type": "string",
        "scope": "columns",
        "columns": [
          "CUSTOMER_ID",
          "CUSTOMER_NAME"
        ],
        "algorithm": "sha256",
        "null_handling": "marker"
      }
    },
    {
      "id": "hash_row",
      "type": "hash_key",
      "config": {
        "output": "ROW_HASH",
        "type": "string",
        "scope": "row",
        "exclude": [
          "CUSTOMER_HASH"
        ],
        "algorithm": "sha256",
        "null_handling": "marker"
      }
    },
    {
      "id": "sk_customer",
      "type": "surrogate_key",
      "config": {
        "output": "CUSTOMER_SK",
        "type": "integer",
        "start": 1000,
        "step": 1
      }
    },
    {
      "id": "tgt_clean",
      "type": "csv_target",
      "config": {
        "path": "target_files/customers_keyed.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "tgt_null_rows",
      "type": "csv_target",
      "config": {
        "path": "target_files/customers_null_rows.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    }
  ],
  "edges": [
    {
      "from": "src_customers.out",
      "to": "rmnull_balance.in"
    },
    {
      "from": "rmnull_balance.out",
      "to": "hash_customer.in"
    },
    {
      "from": "hash_customer.out",
      "to": "hash_row.in"
    },
    {
      "from": "hash_row.out",
      "to": "sk_customer.in"
    },
    {
      "from": "sk_customer.out",
      "to": "tgt_clean.in"
    },
    {
      "from": "rmnull_balance.rejected",
      "to": "tgt_null_rows.in"
    }
  ],
  "layout": {
    "src_customers": {
      "x": 60,
      "y": 100
    },
    "rmnull_balance": {
      "x": 290,
      "y": 100
    },
    "hash_customer": {
      "x": 520,
      "y": 40
    },
    "hash_row": {
      "x": 750,
      "y": 40
    },
    "sk_customer": {
      "x": 980,
      "y": 40
    },
    "tgt_clean": {
      "x": 1210,
      "y": 40
    },
    "tgt_null_rows": {
      "x": 520,
      "y": 200
    }
  }
} },
  pivot_sample: { label: "Sample: pivot order amounts by status, then unpivot them again (needs the sample files)", spec: {
    "spec_version": "1.0",
    "mapping_id": "m_orders_pivot",
    "settings": {
      "error_policy": "reject",
      "rejects_path": "target_files/orders_pivot_rejects.csv"
    },
    "nodes": [
      {
        "id": "src_orders",
        "type": "csv_source",
        "config": {
          "path": "source_files/orders.csv",
          "schema": {
            "ORDER_ID": "integer",
            "CUSTOMER_ID": "integer",
            "AMOUNT": "decimal"
          }
        }
      },
      {
        "id": "pivot_status",
        "type": "pivot",
        "config": {
          "group_by": [
            "CUSTOMER_ID"
          ],
          "pivot_key": "STATUS",
          "value": "AMOUNT",
          "function": "sum",
          "pivot_values": [
            {
              "value": "PAID",
              "column": "PAID_AMOUNT"
            },
            {
              "value": "REFUNDED",
              "column": "REFUNDED_AMOUNT"
            }
          ],
          "unexpected": "reject",
          "missing": "zero"
        }
      },
      {
        "id": "tgt_wide",
        "type": "csv_target",
        "config": {
          "path": "target_files/orders_by_status.csv",
          "strategy": "truncate_load",
          "confirm_truncate": true,
          "fields": [
            {
              "target": "CUSTOMER_ID",
              "source": "CUSTOMER_ID"
            },
            {
              "target": "PAID_AMOUNT",
              "source": "PAID_AMOUNT"
            },
            {
              "target": "REFUNDED_AMOUNT",
              "source": "REFUNDED_AMOUNT"
            }
          ]
        }
      },
      {
        "id": "unpiv_status",
        "type": "unpivot",
        "config": {
          "columns": [
            "PAID_AMOUNT",
            "REFUNDED_AMOUNT"
          ],
          "id_columns": [
            "CUSTOMER_ID"
          ],
          "name_column": "STATUS",
          "value_column": "AMOUNT",
          "labels": {
            "PAID_AMOUNT": "PAID",
            "REFUNDED_AMOUNT": "REFUNDED"
          },
          "value_type": "decimal"
        }
      },
      {
        "id": "tgt_long",
        "type": "csv_target",
        "config": {
          "path": "target_files/orders_long.csv",
          "strategy": "truncate_load",
          "confirm_truncate": true,
          "fields": [
            {
              "target": "CUSTOMER_ID",
              "source": "CUSTOMER_ID"
            },
            {
              "target": "STATUS",
              "source": "STATUS"
            },
            {
              "target": "AMOUNT",
              "source": "AMOUNT"
            }
          ]
        }
      }
    ],
    "edges": [
      {
        "from": "src_orders.out",
        "to": "pivot_status.in"
      },
      {
        "from": "pivot_status.out",
        "to": "tgt_wide.in"
      },
      {
        "from": "pivot_status.out",
        "to": "unpiv_status.in"
      },
      {
        "from": "unpiv_status.out",
        "to": "tgt_long.in"
      }
    ],
    "layout": {
      "src_orders": {
        "x": 40,
        "y": 120
      },
      "pivot_status": {
        "x": 260,
        "y": 120
      },
      "tgt_wide": {
        "x": 480,
        "y": 40
      },
      "unpiv_status": {
        "x": 480,
        "y": 200
      },
      "tgt_long": {
        "x": 700,
        "y": 200
      }
    }
  } },
  mysql_sample: { label: "Sample: CSV to MySQL load (needs the demo_mysql connection)", spec: {
  "spec_version": "1.0",
  "mapping_id": "m_mysql_customer_load",
  "parameters": [
    {
      "name": "p_status",
      "type": "string",
      "default": "ACTIVE"
    },
    {
      "name": "p_min_balance",
      "type": "decimal",
      "default": "1000"
    }
  ],
  "nodes": [
    {
      "id": "src",
      "type": "csv_source",
      "config": {
        "path": "source_files/customers.csv",
        "schema": {
          "CUSTOMER_ID": "integer",
          "BALANCE": "decimal",
          "SIGNUP_DATE": "date"
        }
      }
    },
    {
      "id": "flt",
      "type": "filter",
      "config": {
        "condition": "STATUS = $p_status AND BALANCE > $p_min_balance"
      }
    },
    {
      "id": "exp",
      "type": "expression",
      "config": {
        "outputs": [
          {
            "name": "NAME_UP",
            "expr": "UPPER(TRIM(CUSTOMER_NAME))",
            "type": "string"
          },
          {
            "name": "TIER",
            "expr": "IIF(BALANCE >= 10000, 'GOLD', 'STANDARD')"
          }
        ]
      }
    },
    {
      "id": "tgt",
      "type": "mysql_target",
      "config": {
        "connection": "demo_mysql",
        "object": "dfx_mysql_demo.customers_dim",
        "strategy": "upsert",
        "keys": [
          "customer_id"
        ],
        "fields": [
          {
            "target": "customer_id",
            "source": "CUSTOMER_ID"
          },
          {
            "target": "customer_name",
            "source": "NAME_UP"
          },
          {
            "target": "balance",
            "source": "BALANCE"
          },
          {
            "target": "tier",
            "source": "TIER"
          },
          {
            "target": "signup_date",
            "source": "SIGNUP_DATE"
          }
        ]
      }
    }
  ],
  "edges": [
    {
      "from": "src.out",
      "to": "flt.in"
    },
    {
      "from": "flt.out",
      "to": "exp.in"
    },
    {
      "from": "exp.out",
      "to": "tgt.in"
    }
  ],
  "layout": {
    "src": {
      "x": 80,
      "y": 120
    },
    "flt": {
      "x": 320,
      "y": 120
    },
    "exp": {
      "x": 560,
      "y": 120
    },
    "tgt": {
      "x": 800,
      "y": 120
    }
  }
} },
  validation_sample: { label: "Sample: data validation with valid and invalid outputs (needs the sample files)", spec: {
  "spec_version": "1.0",
  "mapping_id": "m_customer_validation",
  "settings": {
    "error_policy": "reject"
  },
  "nodes": [
    {
      "id": "src_customers",
      "type": "csv_source",
      "config": {
        "path": "source_files/customers.csv"
      }
    },
    {
      "id": "dv_customers",
      "type": "data_validation",
      "config": {
        "config_version": 1,
        "rules": [
          {
            "name": "customer_id_is_integer",
            "type": "data_type",
            "column": "CUSTOMER_ID",
            "expected": "integer",
            "message": "CUSTOMER_ID must be a whole number"
          },
          {
            "name": "name_required",
            "type": "null_check",
            "column": "CUSTOMER_NAME"
          },
          {
            "name": "status_allowed",
            "type": "allowed_values",
            "column": "STATUS",
            "values": [
              "ACTIVE",
              "INACTIVE"
            ]
          },
          {
            "name": "balance_is_number",
            "type": "data_type",
            "column": "BALANCE",
            "expected": "decimal"
          },
          {
            "name": "balance_precision",
            "type": "numeric_precision",
            "column": "BALANCE",
            "precision": 10,
            "scale": 2
          },
          {
            "name": "balance_not_negative",
            "type": "comparison",
            "column": "BALANCE",
            "operator": ">=",
            "value": 0,
            "mandatory": false,
            "description": "Only a warning: negative balances are reviewed, not rejected"
          },
          {
            "name": "signup_is_date",
            "type": "data_type",
            "column": "SIGNUP_DATE",
            "expected": "date"
          },
          {
            "name": "signup_not_before_2020",
            "type": "range",
            "column": "SIGNUP_DATE",
            "value_type": "date",
            "min": "2020-01-01"
          }
        ],
        "invalid_rows": "route",
        "invalid_when": "any_mandatory",
        "actual_value": "none",
        "metadata": {
          "status": "VALIDATION_STATUS",
          "error_count": "VALIDATION_ERROR_COUNT",
          "failed_rules": "VALIDATION_FAILED_RULES",
          "failed_columns": "VALIDATION_FAILED_COLUMNS",
          "messages": "VALIDATION_MESSAGES"
        }
      }
    },
    {
      "id": "tgt_valid",
      "type": "csv_target",
      "config": {
        "path": "target_files/customers_valid.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "tgt_invalid",
      "type": "csv_target",
      "config": {
        "path": "target_files/customers_invalid.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    }
  ],
  "edges": [
    {
      "from": "src_customers.out",
      "to": "dv_customers.in"
    },
    {
      "from": "dv_customers.out",
      "to": "tgt_valid.in"
    },
    {
      "from": "dv_customers.invalid",
      "to": "tgt_invalid.in"
    }
  ],
  "layout": {
    "src_customers": {
      "x": 60,
      "y": 60
    },
    "dv_customers": {
      "x": 285,
      "y": 60
    },
    "tgt_valid": {
      "x": 510,
      "y": 20
    },
    "tgt_invalid": {
      "x": 510,
      "y": 130
    }
  }
} },
  dedup_exists_sample: { label: "Sample: deduplicate contacts and drop blocked customers (needs the sample files)", spec: {
  "spec_version": "1.0",
  "mapping_id": "m_customer_dedup_exists",
  "settings": {
    "error_policy": "reject",
    "rejects_path": "target_files/customer_dedup_rejects.csv"
  },
  "nodes": [
    {
      "id": "src_contacts",
      "type": "csv_source",
      "config": {
        "path": "source_files/customer_contacts.csv",
        "schema": {
          "CUSTOMER_ID": "integer",
          "UPDATED_AT": "date",
          "BALANCE": "decimal"
        }
      }
    },
    {
      "id": "src_blocked",
      "type": "csv_source",
      "config": {
        "path": "source_files/blocked_customers.csv",
        "schema": {
          "CUSTOMER_ID": "integer"
        }
      }
    },
    {
      "id": "dedup_latest",
      "type": "deduplicate",
      "config": {
        "scope": "columns",
        "columns": [
          "CUSTOMER_ID"
        ],
        "keep": "max",
        "value_column": "UPDATED_AT",
        "null_handling": "equal",
        "duplicate_rows": "route"
      }
    },
    {
      "id": "exists_not_blocked",
      "type": "row_existence",
      "config": {
        "mode": "not_exists",
        "conditions": [
          {
            "primary": "CUSTOMER_ID",
            "reference": "CUSTOMER_ID",
            "operator": "="
          }
        ],
        "null_handling": "no_match"
      }
    },
    {
      "id": "tgt_clean",
      "type": "csv_target",
      "config": {
        "path": "target_files/customer_clean.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "tgt_duplicates",
      "type": "csv_target",
      "config": {
        "path": "target_files/customer_duplicates.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    }
  ],
  "edges": [
    {
      "from": "src_contacts.out",
      "to": "dedup_latest.in"
    },
    {
      "from": "dedup_latest.out",
      "to": "exists_not_blocked.primary"
    },
    {
      "from": "src_blocked.out",
      "to": "exists_not_blocked.reference"
    },
    {
      "from": "exists_not_blocked.out",
      "to": "tgt_clean.in"
    },
    {
      "from": "dedup_latest.duplicates",
      "to": "tgt_duplicates.in"
    }
  ],
  "layout": {
    "src_contacts": {
      "x": 60,
      "y": 40
    },
    "dedup_latest": {
      "x": 290,
      "y": 40
    },
    "exists_not_blocked": {
      "x": 520,
      "y": 40
    },
    "tgt_clean": {
      "x": 750,
      "y": 40
    },
    "src_blocked": {
      "x": 290,
      "y": 200
    },
    "tgt_duplicates": {
      "x": 520,
      "y": 200
    }
  }
} },
  lookup_window_router_sample: { label: "Sample: lookup customers, window per customer, route by size (needs the sample files)", spec: {
  "spec_version": "1.0",
  "mapping_id": "m_m12_lookup_window_router",
  "settings": {
    "error_policy": "reject",
    "rejects_path": "target_files/m12_rejects.csv"
  },
  "nodes": [
    {
      "id": "src_orders",
      "type": "csv_source",
      "config": {
        "path": "source_files/orders.csv",
        "schema": {
          "ORDER_ID": "integer",
          "CUSTOMER_ID": "integer",
          "AMOUNT": "decimal"
        }
      }
    },
    {
      "id": "lkp_customer",
      "type": "lookup",
      "config": {
        "source": {
          "type": "csv",
          "path": "source_files/customers.csv",
          "schema": {
            "CUSTOMER_ID": "integer"
          }
        },
        "conditions": [
          {
            "input": "CUSTOMER_ID",
            "operator": "=",
            "lookup": "CUSTOMER_ID"
          }
        ],
        "return_fields": [
          {
            "field": "CUSTOMER_NAME",
            "output": "CUST_NAME",
            "default": "(unknown customer)"
          },
          {
            "field": "STATUS",
            "output": "CUST_STATUS"
          }
        ],
        "multiple_match": "first",
        "no_match": "null"
      }
    },
    {
      "id": "win_orders",
      "type": "window",
      "config": {
        "partition_by": [
          "CUSTOMER_ID"
        ],
        "order_by": [
          {
            "field": "ORDER_ID",
            "order": "asc",
            "nulls": "last"
          }
        ],
        "functions": [
          {
            "name": "ORDER_NO",
            "function": "row_number"
          },
          {
            "name": "PREV_AMOUNT",
            "function": "lag",
            "field": "AMOUNT",
            "offset": 1
          },
          {
            "name": "RUNNING_TOTAL",
            "function": "running_sum",
            "field": "AMOUNT"
          },
          {
            "name": "AVG_LAST_2",
            "function": "moving_avg",
            "field": "AMOUNT",
            "preceding": 1,
            "following": 0
          }
        ]
      }
    },
    {
      "id": "rtr_size",
      "type": "router",
      "config": {
        "mode": "all_matches",
        "groups": [
          {
            "name": "large",
            "match": "all",
            "conditions": [
              {
                "expr": "AMOUNT >= 200"
              }
            ]
          },
          {
            "name": "refunded",
            "match": "all",
            "conditions": [
              {
                "expr": "STATUS = 'REFUNDED'"
              }
            ]
          }
        ]
      }
    },
    {
      "id": "tgt_large",
      "type": "csv_target",
      "config": {
        "path": "target_files/m12_large.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "tgt_refunded",
      "type": "csv_target",
      "config": {
        "path": "target_files/m12_refunded.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "tgt_other",
      "type": "csv_target",
      "config": {
        "path": "target_files/m12_other.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    }
  ],
  "edges": [
    {
      "from": "src_orders.out",
      "to": "lkp_customer.in"
    },
    {
      "from": "lkp_customer.out",
      "to": "win_orders.in"
    },
    {
      "from": "win_orders.out",
      "to": "rtr_size.in"
    },
    {
      "from": "rtr_size.large",
      "to": "tgt_large.in"
    },
    {
      "from": "rtr_size.refunded",
      "to": "tgt_refunded.in"
    },
    {
      "from": "rtr_size.default",
      "to": "tgt_other.in"
    }
  ],
  "layout": {
    "src_orders": {
      "x": 60,
      "y": 60
    },
    "lkp_customer": {
      "x": 285,
      "y": 60
    },
    "win_orders": {
      "x": 510,
      "y": 60
    },
    "rtr_size": {
      "x": 735,
      "y": 60
    },
    "tgt_large": {
      "x": 960,
      "y": 10
    },
    "tgt_refunded": {
      "x": 960,
      "y": 120
    },
    "tgt_other": {
      "x": 960,
      "y": 230
    }
  }
} },
  sql_transform_sample: { label: "Sample: SQL Transformation on customers (needs the sample files)", spec: {
  "spec_version": "1.0",
  "mapping_id": "m_sql_transform_customers",
  "parameters": [
    {
      "name": "p_min_salary",
      "type": "integer",
      "default": "50000"
    }
  ],
  "nodes": [
    {
      "id": "SOURCE_CUSTOMERS",
      "type": "csv_source",
      "config": {
        "path": "source_files/sql_customers.csv",
        "schema": {
          "CUSTOMER_ID": "integer",
          "SALARY": "decimal"
        }
      }
    },
    {
      "id": "SQL_TRANSFORMATION",
      "type": "sql_transform",
      "config": {
        "description": "Upper-cases the names, adds a 10% revised salary and a salary band. Runs in the DataFlowX-managed SQL engine over the incoming rows (the table INPUT).",
        "execution_mode": "managed",
        "sql": "SELECT\n    CUSTOMER_ID,\n    UPPER(FIRST_NAME) AS FIRST_NAME,\n    UPPER(LAST_NAME) AS LAST_NAME,\n    CITY,\n    SALARY,\n    ROUND(SALARY * 1.10, 2) AS REVISED_SALARY,\n    CASE\n        WHEN SALARY >= 70000 THEN 'HIGH'\n        WHEN SALARY >= 55000 THEN 'MEDIUM'\n        ELSE 'LOW'\n    END AS SALARY_CATEGORY\nFROM INPUT\nWHERE SALARY >= :min_salary;",
        "parameters": [
          {
            "name": "min_salary",
            "type": "integer",
            "mapping_parameter": "p_min_salary"
          }
        ],
        "output_columns": [
          {
            "name": "CUSTOMER_ID",
            "type": "integer"
          },
          {
            "name": "FIRST_NAME",
            "type": "string"
          },
          {
            "name": "LAST_NAME",
            "type": "string"
          },
          {
            "name": "CITY",
            "type": "string"
          },
          {
            "name": "SALARY",
            "type": "decimal"
          },
          {
            "name": "REVISED_SALARY",
            "type": "decimal"
          },
          {
            "name": "SALARY_CATEGORY",
            "type": "string"
          }
        ]
      }
    },
    {
      "id": "TARGET_CUSTOMERS",
      "type": "csv_target",
      "config": {
        "path": "target_files/sql_customers_out.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    }
  ],
  "edges": [
    {
      "from": "SOURCE_CUSTOMERS.out",
      "to": "SQL_TRANSFORMATION.in"
    },
    {
      "from": "SQL_TRANSFORMATION.out",
      "to": "TARGET_CUSTOMERS.in"
    }
  ],
  "layout": {
    "SOURCE_CUSTOMERS": {
      "x": 80,
      "y": 120
    },
    "SQL_TRANSFORMATION": {
      "x": 360,
      "y": 120
    },
    "TARGET_CUSTOMERS": {
      "x": 680,
      "y": 120
    }
  }
} },
  transaction_control_sample: { label: "Sample: M34_TC_TRANSACTION_CONTROL_TEST (Transaction Control: commit / rollback before and after, continue, conditional; needs db/demo/m34_tc_setup.sql and demo_pg)", spec: {
  "spec_version": "1.0",
  "mapping_id": "m_m34_tc_transaction_control_test",
  "name": "M34_TC_TRANSACTION_CONTROL_TEST",
  "parameters": [],
  "settings": {
    "error_policy": "fail"
  },
  "nodes": [
    {
      "id": "src_transactions",
      "type": "csv_source",
      "config": {
        "path": "source_files/m34_tc_transactions.csv",
        "schema": {
          "ID": "integer",
          "AMOUNT": "decimal"
        }
      }
    },
    {
      "id": "expr_t1_commit_before",
      "type": "expression",
      "config": {
        "outputs": [
          {
            "name": "AMOUNT_BAND",
            "expr": "IIF(AMOUNT >= 3000, 'HIGH', 'LOW')"
          }
        ]
      }
    },
    {
      "id": "tc_t1_commit_before",
      "type": "transaction_control",
      "config": {
        "expression": "IIF(ID = 8, TC_ROLLBACK_AFTER, IIF(ID = 5, TC_COMMIT_BEFORE, TC_CONTINUE_TRANSACTION))",
        "description": "Scenario t1_commit_before"
      }
    },
    {
      "id": "tgt_t1_commit_before",
      "type": "pg_target",
      "config": {
        "connection": "demo_pg",
        "object": "public.m34_t1_commit_before",
        "strategy": "append",
        "fields": [
          {
            "target": "id",
            "source": "ID"
          },
          {
            "target": "department",
            "source": "DEPARTMENT"
          },
          {
            "target": "status",
            "source": "STATUS"
          },
          {
            "target": "amount",
            "source": "AMOUNT"
          },
          {
            "target": "validation_status",
            "source": "VALIDATION_STATUS"
          }
        ]
      }
    },
    {
      "id": "expr_t2_commit_after",
      "type": "expression",
      "config": {
        "outputs": [
          {
            "name": "AMOUNT_BAND",
            "expr": "IIF(AMOUNT >= 3000, 'HIGH', 'LOW')"
          }
        ]
      }
    },
    {
      "id": "tc_t2_commit_after",
      "type": "transaction_control",
      "config": {
        "expression": "IIF(ID = 8, TC_ROLLBACK_AFTER, IIF(ID = 5, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION))",
        "description": "Scenario t2_commit_after"
      }
    },
    {
      "id": "tgt_t2_commit_after",
      "type": "pg_target",
      "config": {
        "connection": "demo_pg",
        "object": "public.m34_t2_commit_after",
        "strategy": "append",
        "fields": [
          {
            "target": "id",
            "source": "ID"
          },
          {
            "target": "department",
            "source": "DEPARTMENT"
          },
          {
            "target": "status",
            "source": "STATUS"
          },
          {
            "target": "amount",
            "source": "AMOUNT"
          },
          {
            "target": "validation_status",
            "source": "VALIDATION_STATUS"
          }
        ]
      }
    },
    {
      "id": "expr_t3_rollback_before",
      "type": "expression",
      "config": {
        "outputs": [
          {
            "name": "AMOUNT_BAND",
            "expr": "IIF(AMOUNT >= 3000, 'HIGH', 'LOW')"
          }
        ]
      }
    },
    {
      "id": "tc_t3_rollback_before",
      "type": "transaction_control",
      "config": {
        "expression": "IIF(ID = 5, TC_ROLLBACK_BEFORE, TC_CONTINUE_TRANSACTION)",
        "description": "Scenario t3_rollback_before"
      }
    },
    {
      "id": "tgt_t3_rollback_before",
      "type": "pg_target",
      "config": {
        "connection": "demo_pg",
        "object": "public.m34_t3_rollback_before",
        "strategy": "append",
        "fields": [
          {
            "target": "id",
            "source": "ID"
          },
          {
            "target": "department",
            "source": "DEPARTMENT"
          },
          {
            "target": "status",
            "source": "STATUS"
          },
          {
            "target": "amount",
            "source": "AMOUNT"
          },
          {
            "target": "validation_status",
            "source": "VALIDATION_STATUS"
          }
        ]
      }
    },
    {
      "id": "expr_t4_rollback_after",
      "type": "expression",
      "config": {
        "outputs": [
          {
            "name": "AMOUNT_BAND",
            "expr": "IIF(AMOUNT >= 3000, 'HIGH', 'LOW')"
          }
        ]
      }
    },
    {
      "id": "tc_t4_rollback_after",
      "type": "transaction_control",
      "config": {
        "expression": "IIF(ID = 5, TC_ROLLBACK_AFTER, TC_CONTINUE_TRANSACTION)",
        "description": "Scenario t4_rollback_after"
      }
    },
    {
      "id": "tgt_t4_rollback_after",
      "type": "pg_target",
      "config": {
        "connection": "demo_pg",
        "object": "public.m34_t4_rollback_after",
        "strategy": "append",
        "fields": [
          {
            "target": "id",
            "source": "ID"
          },
          {
            "target": "department",
            "source": "DEPARTMENT"
          },
          {
            "target": "status",
            "source": "STATUS"
          },
          {
            "target": "amount",
            "source": "AMOUNT"
          },
          {
            "target": "validation_status",
            "source": "VALIDATION_STATUS"
          }
        ]
      }
    },
    {
      "id": "expr_t5_continue",
      "type": "expression",
      "config": {
        "outputs": [
          {
            "name": "AMOUNT_BAND",
            "expr": "IIF(AMOUNT >= 3000, 'HIGH', 'LOW')"
          }
        ]
      }
    },
    {
      "id": "tc_t5_continue",
      "type": "transaction_control",
      "config": {
        "expression": "TC_CONTINUE_TRANSACTION",
        "description": "Scenario t5_continue"
      }
    },
    {
      "id": "tgt_t5_continue",
      "type": "pg_target",
      "config": {
        "connection": "demo_pg",
        "object": "public.m34_t5_continue",
        "strategy": "append",
        "fields": [
          {
            "target": "id",
            "source": "ID"
          },
          {
            "target": "department",
            "source": "DEPARTMENT"
          },
          {
            "target": "status",
            "source": "STATUS"
          },
          {
            "target": "amount",
            "source": "AMOUNT"
          },
          {
            "target": "validation_status",
            "source": "VALIDATION_STATUS"
          }
        ]
      }
    },
    {
      "id": "expr_t6_conditional",
      "type": "expression",
      "config": {
        "outputs": [
          {
            "name": "AMOUNT_BAND",
            "expr": "IIF(AMOUNT >= 3000, 'HIGH', 'LOW')"
          }
        ]
      }
    },
    {
      "id": "tc_t6_conditional",
      "type": "transaction_control",
      "config": {
        "expression": "IIF(VALIDATION_STATUS = 'ERROR', TC_ROLLBACK_AFTER, IIF(ID = 4, TC_COMMIT_AFTER, TC_CONTINUE_TRANSACTION))",
        "description": "Scenario t6_conditional"
      }
    },
    {
      "id": "tgt_t6_conditional",
      "type": "pg_target",
      "config": {
        "connection": "demo_pg",
        "object": "public.m34_t6_conditional",
        "strategy": "append",
        "fields": [
          {
            "target": "id",
            "source": "ID"
          },
          {
            "target": "department",
            "source": "DEPARTMENT"
          },
          {
            "target": "status",
            "source": "STATUS"
          },
          {
            "target": "amount",
            "source": "AMOUNT"
          },
          {
            "target": "validation_status",
            "source": "VALIDATION_STATUS"
          }
        ]
      }
    }
  ],
  "edges": [
    {
      "from": "src_transactions.out",
      "to": "expr_t1_commit_before.in"
    },
    {
      "from": "expr_t1_commit_before.out",
      "to": "tc_t1_commit_before.in"
    },
    {
      "from": "tc_t1_commit_before.out",
      "to": "tgt_t1_commit_before.in"
    },
    {
      "from": "src_transactions.out",
      "to": "expr_t2_commit_after.in"
    },
    {
      "from": "expr_t2_commit_after.out",
      "to": "tc_t2_commit_after.in"
    },
    {
      "from": "tc_t2_commit_after.out",
      "to": "tgt_t2_commit_after.in"
    },
    {
      "from": "src_transactions.out",
      "to": "expr_t3_rollback_before.in"
    },
    {
      "from": "expr_t3_rollback_before.out",
      "to": "tc_t3_rollback_before.in"
    },
    {
      "from": "tc_t3_rollback_before.out",
      "to": "tgt_t3_rollback_before.in"
    },
    {
      "from": "src_transactions.out",
      "to": "expr_t4_rollback_after.in"
    },
    {
      "from": "expr_t4_rollback_after.out",
      "to": "tc_t4_rollback_after.in"
    },
    {
      "from": "tc_t4_rollback_after.out",
      "to": "tgt_t4_rollback_after.in"
    },
    {
      "from": "src_transactions.out",
      "to": "expr_t5_continue.in"
    },
    {
      "from": "expr_t5_continue.out",
      "to": "tc_t5_continue.in"
    },
    {
      "from": "tc_t5_continue.out",
      "to": "tgt_t5_continue.in"
    },
    {
      "from": "src_transactions.out",
      "to": "expr_t6_conditional.in"
    },
    {
      "from": "expr_t6_conditional.out",
      "to": "tc_t6_conditional.in"
    },
    {
      "from": "tc_t6_conditional.out",
      "to": "tgt_t6_conditional.in"
    }
  ],
  "layout": {
    "src_transactions": {
      "x": 60,
      "y": 300
    },
    "expr_t1_commit_before": {
      "x": 330,
      "y": 0
    },
    "tc_t1_commit_before": {
      "x": 600,
      "y": 0
    },
    "tgt_t1_commit_before": {
      "x": 870,
      "y": 0
    },
    "expr_t2_commit_after": {
      "x": 330,
      "y": 130
    },
    "tc_t2_commit_after": {
      "x": 600,
      "y": 130
    },
    "tgt_t2_commit_after": {
      "x": 870,
      "y": 130
    },
    "expr_t3_rollback_before": {
      "x": 330,
      "y": 260
    },
    "tc_t3_rollback_before": {
      "x": 600,
      "y": 260
    },
    "tgt_t3_rollback_before": {
      "x": 870,
      "y": 260
    },
    "expr_t4_rollback_after": {
      "x": 330,
      "y": 390
    },
    "tc_t4_rollback_after": {
      "x": 600,
      "y": 390
    },
    "tgt_t4_rollback_after": {
      "x": 870,
      "y": 390
    },
    "expr_t5_continue": {
      "x": 330,
      "y": 520
    },
    "tc_t5_continue": {
      "x": 600,
      "y": 520
    },
    "tgt_t5_continue": {
      "x": 870,
      "y": 520
    },
    "expr_t6_conditional": {
      "x": 330,
      "y": 650
    },
    "tc_t6_conditional": {
      "x": 600,
      "y": 650
    },
    "tgt_t6_conditional": {
      "x": 870,
      "y": 650
    }
  }
} },
  rank_sample: { label: "Sample: M32_Rank_Transformation_Test (Rank, Dense Rank, Row Number, partitions, Top / Bottom N, nulls; needs the sample files)", spec: {
  "spec_version": "1.0",
  "mapping_id": "m_m32_rank_transformation_test",
  "settings": {
    "error_policy": "reject",
    "rejects_path": "target_files/m32_rejects.csv"
  },
  "nodes": [
    {
      "id": "src_employees",
      "type": "csv_source",
      "config": {
        "path": "source_files/m32_employees.csv",
        "schema": {
          "EMP_ID": "integer",
          "SALARY": "decimal",
          "EXPERIENCE": "integer",
          "JOIN_DATE": "date"
        }
      }
    },
    {
      "id": "rk_t1_rank_by_salary",
      "type": "rank",
      "config": {
        "partition_by": [],
        "order_by": [
          {
            "field": "SALARY",
            "order": "desc",
            "nulls": "last"
          }
        ],
        "function": "rank",
        "output": "SALARY_RANK",
        "type": "integer",
        "selection": "all"
      }
    },
    {
      "id": "tgt_t1_rank_by_salary",
      "type": "csv_target",
      "config": {
        "path": "target_files/m32_t1_rank.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "rk_t2_dense_rank_by_salary",
      "type": "rank",
      "config": {
        "partition_by": [],
        "order_by": [
          {
            "field": "SALARY",
            "order": "desc",
            "nulls": "last"
          }
        ],
        "function": "dense_rank",
        "output": "SALARY_DENSE_RANK",
        "type": "integer",
        "selection": "all"
      }
    },
    {
      "id": "tgt_t2_dense_rank_by_salary",
      "type": "csv_target",
      "config": {
        "path": "target_files/m32_t2_dense_rank.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "rk_t3_row_number",
      "type": "rank",
      "config": {
        "partition_by": [],
        "order_by": [
          {
            "field": "SALARY",
            "order": "desc",
            "nulls": "last"
          }
        ],
        "function": "row_number",
        "output": "SALARY_ROW_NUMBER",
        "type": "integer",
        "selection": "all"
      }
    },
    {
      "id": "tgt_t3_row_number",
      "type": "csv_target",
      "config": {
        "path": "target_files/m32_t3_row_number.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "rk_t4_department_rank",
      "type": "rank",
      "config": {
        "partition_by": [
          "DEPARTMENT"
        ],
        "order_by": [
          {
            "field": "SALARY",
            "order": "desc",
            "nulls": "last"
          }
        ],
        "function": "rank",
        "output": "DEPT_RANK",
        "type": "integer",
        "selection": "all"
      }
    },
    {
      "id": "tgt_t4_department_rank",
      "type": "csv_target",
      "config": {
        "path": "target_files/m32_t4_department_rank.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "rk_t5_multiple_columns",
      "type": "rank",
      "config": {
        "partition_by": [
          "DEPARTMENT"
        ],
        "order_by": [
          {
            "field": "SALARY",
            "order": "desc",
            "nulls": "last"
          },
          {
            "field": "EXPERIENCE",
            "order": "desc",
            "nulls": "last"
          }
        ],
        "function": "rank",
        "output": "DEPT_RANK_MULTI",
        "type": "integer",
        "selection": "all"
      }
    },
    {
      "id": "tgt_t5_multiple_columns",
      "type": "csv_target",
      "config": {
        "path": "target_files/m32_t5_multiple_columns.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "rk_t6_top3_per_department",
      "type": "rank",
      "config": {
        "partition_by": [
          "DEPARTMENT"
        ],
        "order_by": [
          {
            "field": "SALARY",
            "order": "desc",
            "nulls": "last"
          }
        ],
        "function": "rank",
        "output": "TOP3_RANK",
        "type": "integer",
        "selection": "top",
        "n": 3
      }
    },
    {
      "id": "tgt_t6_top3_per_department",
      "type": "csv_target",
      "config": {
        "path": "target_files/m32_t6_top3.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "rk_t7_bottom3_per_department",
      "type": "rank",
      "config": {
        "partition_by": [
          "DEPARTMENT"
        ],
        "order_by": [
          {
            "field": "SALARY",
            "order": "asc",
            "nulls": "last"
          }
        ],
        "function": "rank",
        "output": "BOTTOM3_RANK",
        "type": "integer",
        "selection": "bottom",
        "n": 3
      }
    },
    {
      "id": "tgt_t7_bottom3_per_department",
      "type": "csv_target",
      "config": {
        "path": "target_files/m32_t7_bottom3.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "rk_t8_nulls_last",
      "type": "rank",
      "config": {
        "partition_by": [],
        "order_by": [
          {
            "field": "SALARY",
            "order": "desc",
            "nulls": "last"
          }
        ],
        "function": "rank",
        "output": "RANK_NULLS_LAST",
        "type": "integer",
        "selection": "all"
      }
    },
    {
      "id": "tgt_t8_nulls_last",
      "type": "csv_target",
      "config": {
        "path": "target_files/m32_t8_nulls_last.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "rk_t8_nulls_first",
      "type": "rank",
      "config": {
        "partition_by": [],
        "order_by": [
          {
            "field": "SALARY",
            "order": "desc",
            "nulls": "first"
          }
        ],
        "function": "rank",
        "output": "RANK_NULLS_FIRST",
        "type": "integer",
        "selection": "all"
      }
    },
    {
      "id": "tgt_t8_nulls_first",
      "type": "csv_target",
      "config": {
        "path": "target_files/m32_t8_nulls_first.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "rk_t9_rank_for_filter",
      "type": "rank",
      "config": {
        "partition_by": [
          "DEPARTMENT"
        ],
        "order_by": [
          {
            "field": "SALARY",
            "order": "desc",
            "nulls": "last"
          }
        ],
        "function": "row_number",
        "output": "DEPT_POSITION",
        "type": "integer",
        "selection": "all"
      }
    },
    {
      "id": "flt_t9_best_per_department",
      "type": "filter",
      "config": {
        "condition": "DEPT_POSITION = 1"
      }
    },
    {
      "id": "tgt_t9_best_per_department",
      "type": "csv_target",
      "config": {
        "path": "target_files/m32_t9_best_per_department.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    }
  ],
  "edges": [
    {
      "from": "src_employees.out",
      "to": "rk_t1_rank_by_salary.in"
    },
    {
      "from": "rk_t1_rank_by_salary.out",
      "to": "tgt_t1_rank_by_salary.in"
    },
    {
      "from": "src_employees.out",
      "to": "rk_t2_dense_rank_by_salary.in"
    },
    {
      "from": "rk_t2_dense_rank_by_salary.out",
      "to": "tgt_t2_dense_rank_by_salary.in"
    },
    {
      "from": "src_employees.out",
      "to": "rk_t3_row_number.in"
    },
    {
      "from": "rk_t3_row_number.out",
      "to": "tgt_t3_row_number.in"
    },
    {
      "from": "src_employees.out",
      "to": "rk_t4_department_rank.in"
    },
    {
      "from": "rk_t4_department_rank.out",
      "to": "tgt_t4_department_rank.in"
    },
    {
      "from": "src_employees.out",
      "to": "rk_t5_multiple_columns.in"
    },
    {
      "from": "rk_t5_multiple_columns.out",
      "to": "tgt_t5_multiple_columns.in"
    },
    {
      "from": "src_employees.out",
      "to": "rk_t6_top3_per_department.in"
    },
    {
      "from": "rk_t6_top3_per_department.out",
      "to": "tgt_t6_top3_per_department.in"
    },
    {
      "from": "src_employees.out",
      "to": "rk_t7_bottom3_per_department.in"
    },
    {
      "from": "rk_t7_bottom3_per_department.out",
      "to": "tgt_t7_bottom3_per_department.in"
    },
    {
      "from": "src_employees.out",
      "to": "rk_t8_nulls_last.in"
    },
    {
      "from": "rk_t8_nulls_last.out",
      "to": "tgt_t8_nulls_last.in"
    },
    {
      "from": "src_employees.out",
      "to": "rk_t8_nulls_first.in"
    },
    {
      "from": "rk_t8_nulls_first.out",
      "to": "tgt_t8_nulls_first.in"
    },
    {
      "from": "src_employees.out",
      "to": "rk_t9_rank_for_filter.in"
    },
    {
      "from": "rk_t9_rank_for_filter.out",
      "to": "flt_t9_best_per_department.in"
    },
    {
      "from": "flt_t9_best_per_department.out",
      "to": "tgt_t9_best_per_department.in"
    }
  ],
  "layout": {
    "src_employees": {
      "x": 60,
      "y": 560
    },
    "rk_t1_rank_by_salary": {
      "x": 330,
      "y": 20
    },
    "tgt_t1_rank_by_salary": {
      "x": 640,
      "y": 20
    },
    "rk_t2_dense_rank_by_salary": {
      "x": 330,
      "y": 120
    },
    "tgt_t2_dense_rank_by_salary": {
      "x": 640,
      "y": 120
    },
    "rk_t3_row_number": {
      "x": 330,
      "y": 220
    },
    "tgt_t3_row_number": {
      "x": 640,
      "y": 220
    },
    "rk_t4_department_rank": {
      "x": 330,
      "y": 320
    },
    "tgt_t4_department_rank": {
      "x": 640,
      "y": 320
    },
    "rk_t5_multiple_columns": {
      "x": 330,
      "y": 420
    },
    "tgt_t5_multiple_columns": {
      "x": 640,
      "y": 420
    },
    "rk_t6_top3_per_department": {
      "x": 330,
      "y": 520
    },
    "tgt_t6_top3_per_department": {
      "x": 640,
      "y": 520
    },
    "rk_t7_bottom3_per_department": {
      "x": 330,
      "y": 620
    },
    "tgt_t7_bottom3_per_department": {
      "x": 640,
      "y": 620
    },
    "rk_t8_nulls_last": {
      "x": 330,
      "y": 720
    },
    "tgt_t8_nulls_last": {
      "x": 640,
      "y": 720
    },
    "rk_t8_nulls_first": {
      "x": 330,
      "y": 820
    },
    "tgt_t8_nulls_first": {
      "x": 640,
      "y": 820
    },
    "rk_t9_rank_for_filter": {
      "x": 330,
      "y": 920
    },
    "flt_t9_best_per_department": {
      "x": 640,
      "y": 920
    },
    "tgt_t9_best_per_department": {
      "x": 950,
      "y": 920
    }
  }
} },
  web_service_sample: { label: "Sample: M33_WebService_Transformation_Test (POST with a dynamic payload, GET, nested JSON, an array answer; needs the sample files and the mock service)", spec: {
  "spec_version": "1.0",
  "mapping_id": "m_m33_webservice_transformation_test",
  "parameters": [
    {
      "name": "WS_BASE_URL",
      "type": "string",
      "default": "http://127.0.0.1:8089"
    }
  ],
  "settings": {
    "error_policy": "reject",
    "rejects_path": "target_files/m33_rejects.csv"
  },
  "nodes": [
    {
      "id": "src_customers",
      "type": "csv_source",
      "config": {
        "path": "source_files/m33_customers.csv",
        "schema": {
          "CUSTOMER_ID": "string",
          "CUSTOMER_NAME": "string",
          "COUNTRY": "string"
        }
      }
    },
    {
      "id": "ws_verify_post",
      "type": "web_service",
      "config": {
        "config_version": 1,
        "description": "POST each customer to the verification service; the answer's nested customer object is read with JSON paths.",
        "method": "POST",
        "url": "{{$WS_BASE_URL}}/verify",
        "timeout_seconds": 10,
        "headers": [
          {
            "name": "X-API-Version",
            "value": "v1"
          }
        ],
        "body": {
          "format": "json",
          "mode": "mapping",
          "fields": [
            {
              "path": "customer_id",
              "kind": "field",
              "field": "CUSTOMER_ID"
            },
            {
              "path": "customer_name",
              "kind": "field",
              "field": "CUSTOMER_NAME"
            },
            {
              "path": "country",
              "kind": "field",
              "field": "COUNTRY"
            }
          ]
        },
        "response": {
          "columns": [
            {
              "name": "WS_RESPONSE_STATUS",
              "path": "status",
              "type": "string"
            },
            {
              "name": "VERIFICATION_STATUS",
              "path": "customer.verification_status",
              "type": "string",
              "required": true
            }
          ]
        },
        "retry": {
          "max_retries": 2,
          "delay_seconds": 0.2,
          "backoff": "exponential",
          "idempotency_key": "Idempotency-Key"
        },
        "status_field": "WS_HTTP_STATUS"
      }
    },
    {
      "id": "expr_display_name",
      "type": "expression",
      "config": {
        "ports": [
          {
            "name": "CUSTOMER_ID",
            "input": true,
            "output": true
          },
          {
            "name": "CUSTOMER_NAME",
            "input": true,
            "output": true
          },
          {
            "name": "COUNTRY",
            "input": true,
            "output": true
          },
          {
            "name": "VERIFICATION_STATUS",
            "input": true,
            "output": true
          },
          {
            "name": "CUSTOMER_DISPLAY_NAME",
            "output": true,
            "type": "string",
            "expr": "CUSTOMER_NAME || ' (' || VERIFICATION_STATUS || ')'"
          }
        ]
      }
    },
    {
      "id": "tgt_t1_verified",
      "type": "csv_target",
      "config": {
        "path": "target_files/m33_t1_customers_verified.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "ws_lookup_get",
      "type": "web_service",
      "config": {
        "config_version": 1,
        "description": "GET one customer by id; a customer the service does not know (404) is data, not an error.",
        "method": "GET",
        "url": "{{$WS_BASE_URL}}/customers/{{CUSTOMER_ID}}",
        "timeout_seconds": 10,
        "response": {
          "columns": [
            {
              "name": "SVC_NAME",
              "path": "customer.customer_name",
              "type": "string"
            },
            {
              "name": "SVC_VERIFICATION",
              "path": "customer.verification_status",
              "type": "string",
              "default": "UNKNOWN"
            }
          ],
          "accept_status": [
            404
          ]
        },
        "retry": {
          "max_retries": 2,
          "delay_seconds": 0.2,
          "backoff": "exponential"
        },
        "cache_identical_requests": true
      }
    },
    {
      "id": "tgt_t2_lookup",
      "type": "csv_target",
      "config": {
        "path": "target_files/m33_t2_customer_lookup.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "ws_list_get",
      "type": "web_service",
      "config": {
        "config_version": 1,
        "description": "GET the customers of a country: the answer holds an array, so one input row can give several output rows.",
        "method": "GET",
        "url": "{{$WS_BASE_URL}}/customers",
        "query": [
          {
            "name": "country",
            "value": "{{COUNTRY}}"
          }
        ],
        "timeout_seconds": 10,
        "response": {
          "records": "data.items",
          "columns": [
            {
              "name": "LISTED_ID",
              "path": "customer_id",
              "type": "string"
            },
            {
              "name": "LISTED_NAME",
              "path": "customer_name",
              "type": "string"
            },
            {
              "name": "LISTED_TOTAL",
              "path": "$.total",
              "type": "integer"
            }
          ]
        },
        "retry": {
          "max_retries": 1,
          "delay_seconds": 0.2,
          "backoff": "exponential"
        }
      }
    },
    {
      "id": "tgt_t3_listed",
      "type": "csv_target",
      "config": {
        "path": "target_files/m33_t3_customers_by_country.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    }
  ],
  "edges": [
    {
      "from": "src_customers.out",
      "to": "ws_verify_post.in"
    },
    {
      "from": "ws_verify_post.out",
      "to": "expr_display_name.in"
    },
    {
      "from": "expr_display_name.out",
      "to": "tgt_t1_verified.in"
    },
    {
      "from": "src_customers.out",
      "to": "ws_lookup_get.in"
    },
    {
      "from": "ws_lookup_get.out",
      "to": "tgt_t2_lookup.in"
    },
    {
      "from": "src_customers.out",
      "to": "ws_list_get.in"
    },
    {
      "from": "ws_list_get.out",
      "to": "tgt_t3_listed.in"
    }
  ],
  "layout": {
    "src_customers": {
      "x": 60,
      "y": 200
    },
    "ws_verify_post": {
      "x": 330,
      "y": 20
    },
    "expr_display_name": {
      "x": 620,
      "y": 20
    },
    "tgt_t1_verified": {
      "x": 910,
      "y": 20
    },
    "ws_lookup_get": {
      "x": 330,
      "y": 200
    },
    "tgt_t2_lookup": {
      "x": 620,
      "y": 200
    },
    "ws_list_get": {
      "x": 330,
      "y": 380
    },
    "tgt_t3_listed": {
      "x": 620,
      "y": 380
    }
  }
} },
  masking_sample: { label: "Sample: M35_MASKING_TRANSFORMATION_TEST (Masking: every technique, new output columns, NULL / empty handling, conditions, rejected values; needs the sample files)", spec: {
    "spec_version": "1.0",
    "mapping_id": "m_m35_masking_transformation_test",
    "name": "M35_MASKING_TRANSFORMATION_TEST",
    "settings": {
      "error_policy": "reject",
      "rejects_path": "target_files/m35_rejects.csv"
    },
    "nodes": [
      {
        "id": "src_customers",
        "type": "csv_source",
        "config": {
          "path": "source_files/m35_masking_customers.csv",
          "schema": {
            "CUSTOMER_ID": "integer",
            "SALARY": "decimal",
            "DATE_OF_BIRTH": "date"
          }
        }
      },
      {
        "id": "msk_t1_all_techniques",
        "type": "masking",
        "config": {
          "description": "Scenario t1: every technique (random, full, format-preserving, partial, constant, character replacement, conditional)",
          "rules": [
            {
              "column": "CUSTOMER_ID",
              "technique": "random",
              "min": "900000",
              "max": "999999"
            },
            {
              "column": "CUSTOMER_NAME",
              "technique": "full",
              "char": "X"
            },
            {
              "column": "EMAIL",
              "technique": "format_preserving",
              "format": "email",
              "email_domain": "example.com"
            },
            {
              "column": "PHONE_NUMBER",
              "technique": "partial",
              "char": "X",
              "keep_prefix": 0,
              "keep_suffix": 4
            },
            {
              "column": "ACCOUNT_NUMBER",
              "technique": "partial",
              "char": "X",
              "keep_prefix": 0,
              "keep_suffix": 4
            },
            {
              "column": "SALARY",
              "technique": "constant",
              "value": "50000.00"
            },
            {
              "column": "DATE_OF_BIRTH",
              "technique": "random",
              "min_date": "1960-01-01",
              "max_date": "2000-12-31"
            },
            {
              "column": "CITY",
              "technique": "char_replace",
              "char": "#",
              "target": "letters"
            },
            {
              "column": "NATIONAL_ID",
              "technique": "conditional",
              "branches": [
                {
                  "condition": "COUNTRY = 'India'",
                  "technique": "format_preserving",
                  "format": "alphanumeric",
                  "keep_prefix": 0,
                  "keep_suffix": 0
                }
              ],
              "otherwise": {
                "technique": "char_replace",
                "char": "*",
                "target": "digits"
              }
            }
          ],
          "keep_original": false,
          "mode": "random",
          "null_handling": "keep",
          "empty_handling": "keep",
          "unknown_condition": "mask",
          "on_error": "reject"
        }
      },
      {
        "id": "exp_t1_check",
        "type": "expression",
        "config": {
          "outputs": [
            {
              "name": "NAME_LENGTH",
              "expr": "LENGTH(CUSTOMER_NAME)",
              "type": "integer"
            },
            {
              "name": "EMAIL_DOMAIN",
              "expr": "SPLIT_PART(EMAIL, '@', 2)",
              "type": "string"
            },
            {
              "name": "PHONE_VISIBLE",
              "expr": "RIGHT(PHONE_NUMBER, 4)",
              "type": "string"
            }
          ]
        }
      },
      {
        "id": "tgt_t1_all_techniques",
        "type": "csv_target",
        "config": {
          "path": "target_files/m35_t1_all_techniques.csv",
          "strategy": "truncate_load",
          "confirm_truncate": true
        }
      },
      {
        "id": "msk_t2_output_columns",
        "type": "masking",
        "config": {
          "description": "Scenario t2: masked values written to new columns; the original columns are removed",
          "rules": [
            {
              "column": "CUSTOMER_NAME",
              "technique": "full",
              "char": "*",
              "output": "MASKED_NAME"
            },
            {
              "column": "PHONE_NUMBER",
              "technique": "format_preserving",
              "format": "phone",
              "output": "MASKED_PHONE"
            },
            {
              "column": "SALARY",
              "technique": "random",
              "min": "30000",
              "max": "90000",
              "scale": 2,
              "output": "MASKED_SALARY"
            }
          ],
          "keep_original": false,
          "mode": "random"
        }
      },
      {
        "id": "tgt_t2_output_columns",
        "type": "csv_target",
        "config": {
          "path": "target_files/m35_t2_output_columns.csv",
          "strategy": "truncate_load",
          "confirm_truncate": true
        }
      },
      {
        "id": "exp_t3_empty",
        "type": "expression",
        "config": {
          "outputs": [
            {
              "name": "REMARKS",
              "expr": "IIF(CUSTOMER_ID = 10006, '', 'on file')",
              "type": "string"
            }
          ]
        }
      },
      {
        "id": "msk_t3_nulls",
        "type": "masking",
        "config": {
          "description": "Scenario t3: NULL and empty strings are masked too (null_handling and empty_handling = mask)",
          "rules": [
            {
              "column": "CUSTOMER_NAME",
              "technique": "constant",
              "value": "ANONYMOUS"
            },
            {
              "column": "CITY",
              "technique": "random",
              "charset": "uppercase",
              "length_mode": "fixed",
              "fixed_length": 6
            },
            {
              "column": "REMARKS",
              "technique": "constant",
              "value": "REDACTED"
            },
            {
              "column": "EMAIL",
              "technique": "null"
            }
          ],
          "null_handling": "mask",
          "empty_handling": "mask",
          "mode": "random"
        }
      },
      {
        "id": "tgt_t3_nulls",
        "type": "csv_target",
        "config": {
          "path": "target_files/m35_t3_nulls.csv",
          "strategy": "truncate_load",
          "confirm_truncate": true
        }
      },
      {
        "id": "msk_t4_conditional",
        "type": "masking",
        "config": {
          "description": "Scenario t4: a condition on single rules (only COUNTRY = India is masked; other rows keep their value)",
          "rules": [
            {
              "column": "PHONE_NUMBER",
              "technique": "partial",
              "char": "X",
              "keep_suffix": 4,
              "condition": "COUNTRY = 'India'"
            },
            {
              "column": "SALARY",
              "technique": "constant",
              "value": "0.00",
              "condition": "COUNTRY = 'India' AND SALARY > 90000"
            }
          ],
          "mode": "random"
        }
      },
      {
        "id": "tgt_t4_conditional",
        "type": "csv_target",
        "config": {
          "path": "target_files/m35_t4_conditional.csv",
          "strategy": "truncate_load",
          "confirm_truncate": true
        }
      },
      {
        "id": "src_invalid",
        "type": "csv_source",
        "config": {
          "path": "source_files/m35_masking_invalid.csv",
          "schema": {
            "ID": "integer"
          }
        }
      },
      {
        "id": "msk_t5_errors",
        "type": "masking",
        "config": {
          "description": "Scenario t5: an invalid email and an impossible date are rejected, never passed on unmasked",
          "rules": [
            {
              "column": "EMAIL",
              "technique": "format_preserving",
              "format": "email"
            },
            {
              "column": "DOB_TEXT",
              "technique": "format_preserving",
              "format": "date",
              "date_format": "%d/%m/%Y",
              "max_shift_days": 30
            }
          ],
          "mode": "random",
          "on_error": "reject"
        }
      },
      {
        "id": "tgt_t5_errors",
        "type": "csv_target",
        "config": {
          "path": "target_files/m35_t5_errors.csv",
          "strategy": "truncate_load",
          "confirm_truncate": true
        }
      }
    ],
    "edges": [
      {
        "from": "src_customers.out",
        "to": "msk_t1_all_techniques.in"
      },
      {
        "from": "msk_t1_all_techniques.out",
        "to": "exp_t1_check.in"
      },
      {
        "from": "exp_t1_check.out",
        "to": "tgt_t1_all_techniques.in"
      },
      {
        "from": "src_customers.out",
        "to": "msk_t2_output_columns.in"
      },
      {
        "from": "msk_t2_output_columns.out",
        "to": "tgt_t2_output_columns.in"
      },
      {
        "from": "src_customers.out",
        "to": "exp_t3_empty.in"
      },
      {
        "from": "exp_t3_empty.out",
        "to": "msk_t3_nulls.in"
      },
      {
        "from": "msk_t3_nulls.out",
        "to": "tgt_t3_nulls.in"
      },
      {
        "from": "src_customers.out",
        "to": "msk_t4_conditional.in"
      },
      {
        "from": "msk_t4_conditional.out",
        "to": "tgt_t4_conditional.in"
      },
      {
        "from": "src_invalid.out",
        "to": "msk_t5_errors.in"
      },
      {
        "from": "msk_t5_errors.out",
        "to": "tgt_t5_errors.in"
      }
    ],
    "layout": {
      "src_customers": {
        "x": 60,
        "y": 300
      },
      "msk_t1_all_techniques": {
        "x": 330,
        "y": 20
      },
      "exp_t1_check": {
        "x": 600,
        "y": 20
      },
      "tgt_t1_all_techniques": {
        "x": 880,
        "y": 20
      },
      "msk_t2_output_columns": {
        "x": 330,
        "y": 160
      },
      "tgt_t2_output_columns": {
        "x": 640,
        "y": 160
      },
      "exp_t3_empty": {
        "x": 330,
        "y": 300
      },
      "msk_t3_nulls": {
        "x": 600,
        "y": 300
      },
      "tgt_t3_nulls": {
        "x": 880,
        "y": 300
      },
      "msk_t4_conditional": {
        "x": 330,
        "y": 440
      },
      "tgt_t4_conditional": {
        "x": 640,
        "y": 440
      },
      "src_invalid": {
        "x": 60,
        "y": 600
      },
      "msk_t5_errors": {
        "x": 330,
        "y": 600
      },
      "tgt_t5_errors": {
        "x": 640,
        "y": 600
      }
    }
  } },
  normalizer_sample: { label: "Sample: M36_Normalizer_Test_Mapping (Normalizer: repeating columns to rows, several groups sequential and aligned, NULL / empty handling, datatype conversion with a rejected record; needs the sample files)", spec: {
      "spec_version": "1.0",
      "mapping_id": "m_m36_normalizer_test_mapping",
      "name": "M36_Normalizer_Test_Mapping",
      "settings": {
        "error_policy": "reject",
        "rejects_path": "target_files/m36_rejects.csv"
      },
      "nodes": [
        {
          "id": "src_skills",
          "type": "csv_source",
          "config": {
            "path": "source_files/m36_normalizer_skills.csv",
            "schema": {
              "EMP_ID": "integer"
            }
          }
        },
        {
          "id": "nrm_t1_skills",
          "type": "normalizer",
          "config": {
            "description": "Scenario t1 (the brief): SKILL_1..3 -> SKILL + OCCURRENCE, NULL and empty values skipped",
            "groups": [
              {
                "name": "SKILL",
                "output": "SKILL",
                "type": "auto",
                "enabled": true,
                "columns": [
                  {
                    "column": "SKILL_1",
                    "occurrence": 1,
                    "enabled": true
                  },
                  {
                    "column": "SKILL_2",
                    "occurrence": 2,
                    "enabled": true
                  },
                  {
                    "column": "SKILL_3",
                    "occurrence": 3,
                    "enabled": true
                  }
                ]
              }
            ],
            "occurrence_field": "OCCURRENCE",
            "occurrence_numbering": "position",
            "null_handling": "skip",
            "empty_handling": "skip",
            "blank_handling": "as_empty",
            "empty_record": "drop",
            "multi_group": "sequential",
            "missing_columns": "error",
            "on_error": "reject"
          }
        },
        {
          "id": "tgt_t1_skills",
          "type": "csv_target",
          "config": {
            "path": "target_files/m36_t1_skills.csv",
            "strategy": "truncate_load",
            "confirm_truncate": true
          }
        },
        {
          "id": "exp_t1b_check",
          "type": "expression",
          "config": {
            "outputs": [
              {
                "name": "SKILL_LENGTH",
                "expr": "LENGTH(SKILL)",
                "type": "integer"
              }
            ]
          }
        },
        {
          "id": "tgt_t1b_expression",
          "type": "csv_target",
          "config": {
            "path": "target_files/m36_t1b_expression.csv",
            "strategy": "truncate_load",
            "confirm_truncate": true
          }
        },
        {
          "id": "src_customers",
          "type": "csv_source",
          "config": {
            "path": "source_files/m36_normalizer_customers.csv",
            "schema": {
              "CUSTOMER_ID": "integer"
            }
          }
        },
        {
          "id": "nrm_t2_phones",
          "type": "normalizer",
          "config": {
            "description": "Scenario t2: PHONE_1..3 -> PHONE_NUMBER + PHONE_TYPE (name of the input column); no occurrence field",
            "groups": [
              {
                "name": "PHONE",
                "output": "PHONE_NUMBER",
                "type": "auto",
                "enabled": true,
                "columns": [
                  {
                    "column": "PHONE_1",
                    "occurrence": 1,
                    "enabled": true
                  },
                  {
                    "column": "PHONE_2",
                    "occurrence": 2,
                    "enabled": true
                  },
                  {
                    "column": "PHONE_3",
                    "occurrence": 3,
                    "enabled": true
                  }
                ]
              }
            ],
            "source_field": "PHONE_TYPE",
            "null_handling": "skip",
            "empty_handling": "skip",
            "multi_group": "sequential",
            "occurrence_numbering": "position",
            "blank_handling": "as_empty",
            "empty_record": "drop",
            "missing_columns": "error",
            "on_error": "reject",
            "occurrence_field": ""
          }
        },
        {
          "id": "tgt_t2_phones",
          "type": "csv_target",
          "config": {
            "path": "target_files/m36_t2_phones.csv",
            "strategy": "truncate_load",
            "confirm_truncate": true
          }
        },
        {
          "id": "src_employees",
          "type": "csv_source",
          "config": {
            "path": "source_files/m36_normalizer_employees.csv",
            "schema": {
              "EMP_ID": "integer"
            }
          }
        },
        {
          "id": "nrm_t3_sequential",
          "type": "normalizer",
          "config": {
            "description": "Scenario t3: two groups, sequential: every group expands on its own, the other group's field is NULL",
            "groups": [
              {
                "name": "SKILL",
                "output": "SKILL",
                "type": "auto",
                "enabled": true,
                "columns": [
                  {
                    "column": "SKILL_1",
                    "occurrence": 1,
                    "enabled": true
                  },
                  {
                    "column": "SKILL_2",
                    "occurrence": 2,
                    "enabled": true
                  }
                ]
              },
              {
                "name": "CERT",
                "output": "CERT",
                "type": "auto",
                "enabled": true,
                "columns": [
                  {
                    "column": "CERT_1",
                    "occurrence": 1,
                    "enabled": true
                  },
                  {
                    "column": "CERT_2",
                    "occurrence": 2,
                    "enabled": true
                  }
                ]
              }
            ],
            "multi_group": "sequential",
            "group_field": "GROUP_NAME",
            "occurrence_field": "OCCURRENCE",
            "null_handling": "skip",
            "empty_handling": "skip",
            "occurrence_numbering": "position",
            "blank_handling": "as_empty",
            "empty_record": "drop",
            "missing_columns": "error",
            "on_error": "reject"
          }
        },
        {
          "id": "tgt_t3_sequential",
          "type": "csv_target",
          "config": {
            "path": "target_files/m36_t3_sequential.csv",
            "strategy": "truncate_load",
            "confirm_truncate": true
          }
        },
        {
          "id": "nrm_t4_align",
          "type": "normalizer",
          "config": {
            "description": "Scenario t4: two groups, aligned: row k holds the k-th SKILL and the k-th CERT (NULL when a group has fewer values)",
            "groups": [
              {
                "name": "SKILL",
                "output": "SKILL",
                "type": "auto",
                "enabled": true,
                "columns": [
                  {
                    "column": "SKILL_1",
                    "occurrence": 1,
                    "enabled": true
                  },
                  {
                    "column": "SKILL_2",
                    "occurrence": 2,
                    "enabled": true
                  }
                ]
              },
              {
                "name": "CERT",
                "output": "CERT",
                "type": "auto",
                "enabled": true,
                "columns": [
                  {
                    "column": "CERT_1",
                    "occurrence": 1,
                    "enabled": true
                  },
                  {
                    "column": "CERT_2",
                    "occurrence": 2,
                    "enabled": true
                  }
                ]
              }
            ],
            "multi_group": "align",
            "occurrence_field": "ROW_NO",
            "null_handling": "skip",
            "empty_handling": "skip",
            "occurrence_numbering": "sequence",
            "blank_handling": "as_empty",
            "empty_record": "drop",
            "missing_columns": "error",
            "on_error": "reject"
          }
        },
        {
          "id": "tgt_t4_align",
          "type": "csv_target",
          "config": {
            "path": "target_files/m36_t4_align.csv",
            "strategy": "truncate_load",
            "confirm_truncate": true
          }
        },
        {
          "id": "src_scores",
          "type": "csv_source",
          "config": {
            "path": "source_files/m36_normalizer_scores.csv",
            "schema": {}
          }
        },
        {
          "id": "nrm_t5_scores",
          "type": "normalizer",
          "config": {
            "description": "Scenario t5: scores converted to integer; 'abc' cannot be converted: that input record is rejected",
            "groups": [
              {
                "name": "SCORE",
                "output": "SCORE",
                "type": "integer",
                "enabled": true,
                "columns": [
                  {
                    "column": "SCORE_1",
                    "occurrence": 1,
                    "enabled": true
                  },
                  {
                    "column": "SCORE_2",
                    "occurrence": 2,
                    "enabled": true
                  },
                  {
                    "column": "SCORE_3",
                    "occurrence": 3,
                    "enabled": true
                  }
                ]
              }
            ],
            "occurrence_field": "ATTEMPT",
            "null_handling": "skip",
            "empty_handling": "skip",
            "on_error": "reject",
            "multi_group": "sequential",
            "occurrence_numbering": "position",
            "blank_handling": "as_empty",
            "empty_record": "drop",
            "missing_columns": "error"
          }
        },
        {
          "id": "tgt_t5_scores",
          "type": "csv_target",
          "config": {
            "path": "target_files/m36_t5_scores.csv",
            "strategy": "truncate_load",
            "confirm_truncate": true
          }
        },
        {
          "id": "src_skills_raw",
          "type": "csv_source",
          "config": {
            "path": "source_files/m36_normalizer_skills.csv",
            "schema": {
              "EMP_ID": "integer"
            },
            "empty_as_null": false
          }
        },
        {
          "id": "nrm_t6_keep_empty",
          "type": "normalizer",
          "config": {
            "description": "Scenario t6: empty text is kept as a value (the source keeps empty text), and a record without any row still gives one row",
            "groups": [
              {
                "name": "SKILL",
                "output": "SKILL",
                "type": "auto",
                "enabled": true,
                "columns": [
                  {
                    "column": "SKILL_1",
                    "occurrence": 1,
                    "enabled": true
                  },
                  {
                    "column": "SKILL_2",
                    "occurrence": 2,
                    "enabled": true
                  },
                  {
                    "column": "SKILL_3",
                    "occurrence": 3,
                    "enabled": true
                  }
                ]
              }
            ],
            "occurrence_field": "OCCURRENCE",
            "null_handling": "skip",
            "empty_handling": "keep",
            "blank_handling": "as_empty",
            "empty_record": "keep_one",
            "multi_group": "sequential",
            "occurrence_numbering": "position",
            "missing_columns": "error",
            "on_error": "reject"
          }
        },
        {
          "id": "exp_t6_len",
          "type": "expression",
          "config": {
            "outputs": [
              {
                "name": "SKILL_LENGTH",
                "expr": "LENGTH(SKILL)",
                "type": "integer"
              }
            ]
          }
        },
        {
          "id": "tgt_t6_keep_empty",
          "type": "csv_target",
          "config": {
            "path": "target_files/m36_t6_keep_empty.csv",
            "strategy": "truncate_load",
            "confirm_truncate": true
          }
        }
      ],
      "edges": [
        {
          "from": "src_skills.out",
          "to": "nrm_t1_skills.in"
        },
        {
          "from": "nrm_t1_skills.out",
          "to": "tgt_t1_skills.in"
        },
        {
          "from": "nrm_t1_skills.out",
          "to": "exp_t1b_check.in"
        },
        {
          "from": "exp_t1b_check.out",
          "to": "tgt_t1b_expression.in"
        },
        {
          "from": "src_customers.out",
          "to": "nrm_t2_phones.in"
        },
        {
          "from": "nrm_t2_phones.out",
          "to": "tgt_t2_phones.in"
        },
        {
          "from": "src_employees.out",
          "to": "nrm_t3_sequential.in"
        },
        {
          "from": "nrm_t3_sequential.out",
          "to": "tgt_t3_sequential.in"
        },
        {
          "from": "src_employees.out",
          "to": "nrm_t4_align.in"
        },
        {
          "from": "nrm_t4_align.out",
          "to": "tgt_t4_align.in"
        },
        {
          "from": "src_scores.out",
          "to": "nrm_t5_scores.in"
        },
        {
          "from": "nrm_t5_scores.out",
          "to": "tgt_t5_scores.in"
        },
        {
          "from": "src_skills_raw.out",
          "to": "nrm_t6_keep_empty.in"
        },
        {
          "from": "nrm_t6_keep_empty.out",
          "to": "exp_t6_len.in"
        },
        {
          "from": "exp_t6_len.out",
          "to": "tgt_t6_keep_empty.in"
        }
      ],
      "layout": {
        "src_skills": {
          "x": 60,
          "y": 20
        },
        "nrm_t1_skills": {
          "x": 330,
          "y": 20
        },
        "tgt_t1_skills": {
          "x": 620,
          "y": 20
        },
        "exp_t1b_check": {
          "x": 620,
          "y": 120
        },
        "tgt_t1b_expression": {
          "x": 880,
          "y": 120
        },
        "src_customers": {
          "x": 60,
          "y": 260
        },
        "nrm_t2_phones": {
          "x": 330,
          "y": 260
        },
        "tgt_t2_phones": {
          "x": 620,
          "y": 260
        },
        "src_employees": {
          "x": 60,
          "y": 380
        },
        "nrm_t3_sequential": {
          "x": 330,
          "y": 380
        },
        "tgt_t3_sequential": {
          "x": 620,
          "y": 380
        },
        "nrm_t4_align": {
          "x": 330,
          "y": 500
        },
        "tgt_t4_align": {
          "x": 620,
          "y": 500
        },
        "src_scores": {
          "x": 60,
          "y": 620
        },
        "nrm_t5_scores": {
          "x": 330,
          "y": 620
        },
        "tgt_t5_scores": {
          "x": 620,
          "y": 620
        },
        "src_skills_raw": {
          "x": 60,
          "y": 740
        },
        "nrm_t6_keep_empty": {
          "x": 330,
          "y": 740
        },
        "exp_t6_len": {
          "x": 620,
          "y": 740
        },
        "tgt_t6_keep_empty": {
          "x": 880,
          "y": 740
        }
      }
    } },
  sequence_sample: { label: "Sample: M37_Sequence_Generator_Test (Sequence Generator: start value, increment, negative increment, cycle, SMALLINT limit, NEXTVAL / CURRVAL, downstream Expression; needs the sample files)", spec: {
        "spec_version": "1.0",
        "mapping_id": "m_m37_sequence_generator_test",
        "name": "M37_Sequence_Generator_Test",
        "settings": {
          "error_policy": "reject",
          "rejects_path": "target_files/m37_rejects.csv"
        },
        "nodes": [
          {
            "id": "src_orders",
            "type": "csv_source",
            "config": {
              "path": "source_files/m37_sequence_orders.csv",
              "schema": {
                "ORDER_ID": "integer"
              }
            }
          },
          {
            "id": "src_empty",
            "type": "csv_source",
            "config": {
              "path": "source_files/m37_sequence_empty.csv",
              "schema": {
                "ORDER_ID": "integer"
              }
            }
          },
          {
            "id": "seq_t1",
            "type": "sequence_generator",
            "config": {
              "sequence_name": "seq_t1",
              "description": "Basic: Start 1, Increment 1 (test case 1; also case 5, every record exactly one value)",
              "start_value": 1,
              "increment_by": 1
            }
          },
          {
            "id": "tgt_t1",
            "type": "csv_target",
            "config": {
              "path": "target_files/m37_t1_basic.csv",
              "strategy": "truncate_load",
              "confirm_truncate": true
            }
          },
          {
            "id": "seq_t2",
            "type": "sequence_generator",
            "config": {
              "sequence_name": "seq_t2",
              "description": "Custom start value 1000 (test case 2)",
              "start_value": 1000,
              "increment_by": 1
            }
          },
          {
            "id": "tgt_t2",
            "type": "csv_target",
            "config": {
              "path": "target_files/m37_t2_start1000.csv",
              "strategy": "truncate_load",
              "confirm_truncate": true
            }
          },
          {
            "id": "seq_t3",
            "type": "sequence_generator",
            "config": {
              "sequence_name": "seq_t3",
              "description": "Custom increment: Start 10, Increment 5 (test case 3)",
              "start_value": 10,
              "increment_by": 5
            }
          },
          {
            "id": "tgt_t3",
            "type": "csv_target",
            "config": {
              "path": "target_files/m37_t3_increment5.csv",
              "strategy": "truncate_load",
              "confirm_truncate": true
            }
          },
          {
            "id": "seq_t4",
            "type": "sequence_generator",
            "config": {
              "sequence_name": "seq_t4",
              "description": "Negative increment: Start 100, Increment -10 (test case 4)",
              "start_value": 100,
              "increment_by": -10
            }
          },
          {
            "id": "tgt_t4",
            "type": "csv_target",
            "config": {
              "path": "target_files/m37_t4_negative.csv",
              "strategy": "truncate_load",
              "confirm_truncate": true
            }
          },
          {
            "id": "seq_t5",
            "type": "sequence_generator",
            "config": {
              "sequence_name": "seq_t5",
              "description": "Every incoming record receives exactly one value (test case 5)",
              "start_value": 1,
              "increment_by": 1
            }
          },
          {
            "id": "tgt_t5",
            "type": "csv_target",
            "config": {
              "path": "target_files/m37_t5_every_record.csv",
              "strategy": "truncate_load",
              "confirm_truncate": true
            }
          },
          {
            "id": "seq_t8",
            "type": "sequence_generator",
            "config": {
              "sequence_name": "seq_t8",
              "description": "End Value 5 with Cycle: 1..5 then back to the Start Value (test case 8)",
              "start_value": 1,
              "increment_by": 1,
              "end_value": 5,
              "cycle": true
            }
          },
          {
            "id": "tgt_t8",
            "type": "csv_target",
            "config": {
              "path": "target_files/m37_t8_cycle.csv",
              "strategy": "truncate_load",
              "confirm_truncate": true
            }
          },
          {
            "id": "seq_t9",
            "type": "sequence_generator",
            "config": {
              "sequence_name": "seq_t9",
              "description": "SMALLINT: 12 values end exactly at the datatype limit 32767 (test case 9)",
              "start_value": 32756,
              "increment_by": 1,
              "data_type": "smallint"
            }
          },
          {
            "id": "tgt_t9",
            "type": "csv_target",
            "config": {
              "path": "target_files/m37_t9_smallint.csv",
              "strategy": "truncate_load",
              "confirm_truncate": true
            }
          },
          {
            "id": "seq_t13",
            "type": "sequence_generator",
            "config": {
              "sequence_name": "seq_t13",
              "description": "NEXTVAL advances, CURRVAL is the current value (test case 13)",
              "start_value": 100,
              "increment_by": 10
            }
          },
          {
            "id": "tgt_t13",
            "type": "csv_target",
            "config": {
              "path": "target_files/m37_t13_currval.csv",
              "strategy": "truncate_load",
              "confirm_truncate": true
            }
          },
          {
            "id": "seq_t6",
            "type": "sequence_generator",
            "config": {
              "sequence_name": "seq_t6",
              "description": "Empty input: zero records, no error (test case 6)",
              "start_value": 1,
              "increment_by": 1
            }
          },
          {
            "id": "tgt_t6",
            "type": "csv_target",
            "config": {
              "path": "target_files/m37_t6_empty.csv",
              "strategy": "truncate_load",
              "confirm_truncate": true
            }
          },
          {
            "id": "seq_t15",
            "type": "sequence_generator",
            "config": {
              "sequence_name": "seq_t15",
              "description": "Downstream integration: an Expression uses NEXTVAL, the Target stores the result (test case 15)",
              "start_value": 100,
              "increment_by": 1
            }
          },
          {
            "id": "exp_t15",
            "type": "expression",
            "config": {
              "outputs": [
                {
                  "name": "ORDER_KEY",
                  "expr": "'ORD-' || ORDER_ID || '-' || LPAD(NEXTVAL, 6, '0')",
                  "type": "string"
                }
              ]
            }
          },
          {
            "id": "tgt_t15",
            "type": "csv_target",
            "config": {
              "path": "target_files/m37_t15_downstream.csv",
              "strategy": "truncate_load",
              "confirm_truncate": true
            }
          }
        ],
        "edges": [
          {
            "from": "src_orders.out",
            "to": "seq_t1.in"
          },
          {
            "from": "seq_t1.out",
            "to": "tgt_t1.in"
          },
          {
            "from": "src_orders.out",
            "to": "seq_t2.in"
          },
          {
            "from": "seq_t2.out",
            "to": "tgt_t2.in"
          },
          {
            "from": "src_orders.out",
            "to": "seq_t3.in"
          },
          {
            "from": "seq_t3.out",
            "to": "tgt_t3.in"
          },
          {
            "from": "src_orders.out",
            "to": "seq_t4.in"
          },
          {
            "from": "seq_t4.out",
            "to": "tgt_t4.in"
          },
          {
            "from": "src_orders.out",
            "to": "seq_t5.in"
          },
          {
            "from": "seq_t5.out",
            "to": "tgt_t5.in"
          },
          {
            "from": "src_orders.out",
            "to": "seq_t8.in"
          },
          {
            "from": "seq_t8.out",
            "to": "tgt_t8.in"
          },
          {
            "from": "src_orders.out",
            "to": "seq_t9.in"
          },
          {
            "from": "seq_t9.out",
            "to": "tgt_t9.in"
          },
          {
            "from": "src_orders.out",
            "to": "seq_t13.in"
          },
          {
            "from": "seq_t13.out",
            "to": "tgt_t13.in"
          },
          {
            "from": "src_empty.out",
            "to": "seq_t6.in"
          },
          {
            "from": "seq_t6.out",
            "to": "tgt_t6.in"
          },
          {
            "from": "src_orders.out",
            "to": "seq_t15.in"
          },
          {
            "from": "seq_t15.out",
            "to": "exp_t15.in"
          },
          {
            "from": "exp_t15.out",
            "to": "tgt_t15.in"
          }
        ],
        "layout": {
          "src_orders": {
            "x": 40,
            "y": 420
          },
          "src_empty": {
            "x": 40,
            "y": 1380
          },
          "seq_t1": {
            "x": 360,
            "y": 40
          },
          "tgt_t1": {
            "x": 700,
            "y": 40
          },
          "seq_t2": {
            "x": 360,
            "y": 180
          },
          "tgt_t2": {
            "x": 700,
            "y": 180
          },
          "seq_t3": {
            "x": 360,
            "y": 320
          },
          "tgt_t3": {
            "x": 700,
            "y": 320
          },
          "seq_t4": {
            "x": 360,
            "y": 460
          },
          "tgt_t4": {
            "x": 700,
            "y": 460
          },
          "seq_t5": {
            "x": 360,
            "y": 600
          },
          "tgt_t5": {
            "x": 700,
            "y": 600
          },
          "seq_t8": {
            "x": 360,
            "y": 740
          },
          "tgt_t8": {
            "x": 700,
            "y": 740
          },
          "seq_t9": {
            "x": 360,
            "y": 880
          },
          "tgt_t9": {
            "x": 700,
            "y": 880
          },
          "seq_t13": {
            "x": 360,
            "y": 1020
          },
          "tgt_t13": {
            "x": 700,
            "y": 1020
          },
          "seq_t6": {
            "x": 360,
            "y": 1380
          },
          "tgt_t6": {
            "x": 700,
            "y": 1380
          },
          "seq_t15": {
            "x": 360,
            "y": 1180
          },
          "exp_t15": {
            "x": 700,
            "y": 1180
          },
          "tgt_t15": {
            "x": 1040,
            "y": 1180
          }
        }
      } },
  stored_procedure_postgres_sample: { label: "Sample: M38_Stored_Procedure_Test_PostgreSQL (Stored Procedure on PostgreSQL: customer account processing, OUT parameters and a result-set function, rejected records; needs the test database objects from samples/sql and a connection named db_m38_pg_sp_test)", spec: {
        "spec_version": "1.0",
        "mapping_id": "m_m38_stored_procedure_test_postgres",
        "name": "M38_Stored_Procedure_Test_PostgreSQL",
        "settings": {
          "error_policy": "reject",
          "rejects_path": "target_files/m38_rejects_postgres.csv"
        },
        "nodes": [
          {
            "id": "src_customers",
            "type": "csv_source",
            "config": {
              "path": "source_files/m38_customer_accounts.csv",
              "schema": {
                "CUSTOMER_ID": "integer",
                "ACCOUNT_BALANCE": "decimal"
              }
            }
          },
          {
            "id": "exp_prepare",
            "type": "expression",
            "config": {
              "outputs": [
                {
                  "name": "CUSTOMER_ID_IN",
                  "expr": "CUSTOMER_ID",
                  "type": "integer"
                },
                {
                  "name": "CUSTOMER_NAME_IN",
                  "expr": "TRIM(CUSTOMER_NAME)",
                  "type": "string"
                },
                {
                  "name": "ACCOUNT_TYPE_IN",
                  "expr": "UPPER(ACCOUNT_TYPE)",
                  "type": "string"
                },
                {
                  "name": "BALANCE_IN",
                  "expr": "ACCOUNT_BALANCE",
                  "type": "decimal"
                }
              ]
            }
          },
          {
            "id": "sp_account",
            "type": "stored_procedure",
            "config": {
              "connection": "db_m38_pg_sp_test",
              "schema": "dfx_sp",
              "procedure": "sp_process_customer_account",
              "routine_type": "procedure",
              "description": "Validates the customer, applies the account rule, returns status, message and reference",
              "parameters": [
                {
                  "name": "in_customer_id",
                  "direction": "in",
                  "data_type": "integer",
                  "source": "field",
                  "value": "CUSTOMER_ID_IN"
                },
                {
                  "name": "in_customer_name",
                  "direction": "in",
                  "data_type": "text",
                  "source": "field",
                  "value": "CUSTOMER_NAME_IN"
                },
                {
                  "name": "in_account_type",
                  "direction": "in",
                  "data_type": "text",
                  "source": "field",
                  "value": "ACCOUNT_TYPE_IN"
                },
                {
                  "name": "in_account_balance",
                  "direction": "in",
                  "data_type": "numeric",
                  "source": "field",
                  "value": "BALANCE_IN"
                },
                {
                  "name": "out_process_status",
                  "direction": "out",
                  "data_type": "text",
                  "output_field": "OUT_PROCESS_STATUS"
                },
                {
                  "name": "out_process_message",
                  "direction": "out",
                  "data_type": "text",
                  "output_field": "OUT_PROCESS_MESSAGE"
                },
                {
                  "name": "out_account_reference",
                  "direction": "out",
                  "data_type": "text",
                  "output_field": "OUT_ACCOUNT_REFERENCE"
                }
              ],
              "on_error": "reject",
              "transaction": "commit_each_call",
              "timeout_seconds": 60,
              "result_handling": "off"
            }
          },
          {
            "id": "sp_account_result",
            "type": "stored_procedure",
            "config": {
              "connection": "db_m38_pg_sp_test",
              "schema": "dfx_sp",
              "procedure": "fn_customer_account_result",
              "routine_type": "function",
              "description": "A PostgreSQL function returns the result set (a procedure cannot)",
              "parameters": [
                {
                  "name": "in_customer_id",
                  "direction": "in",
                  "data_type": "integer",
                  "source": "field",
                  "value": "CUSTOMER_ID_IN"
                },
                {
                  "name": "in_customer_name",
                  "direction": "in",
                  "data_type": "text",
                  "source": "field",
                  "value": "CUSTOMER_NAME_IN"
                },
                {
                  "name": "in_account_type",
                  "direction": "in",
                  "data_type": "text",
                  "source": "field",
                  "value": "ACCOUNT_TYPE_IN"
                },
                {
                  "name": "in_account_balance",
                  "direction": "in",
                  "data_type": "numeric",
                  "source": "field",
                  "value": "BALANCE_IN"
                }
              ],
              "result_handling": "rows",
              "result_columns": [
                {
                  "name": "CUSTOMER_ID",
                  "type": "integer",
                  "output_field": "RS_CUSTOMER_ID"
                },
                {
                  "name": "CUSTOMER_NAME",
                  "type": "string",
                  "output_field": "RS_CUSTOMER_NAME"
                },
                {
                  "name": "ACCOUNT_REFERENCE",
                  "type": "string",
                  "output_field": "RS_ACCOUNT_REFERENCE"
                },
                {
                  "name": "ACCOUNT_STATUS",
                  "type": "string",
                  "output_field": "RS_ACCOUNT_STATUS"
                },
                {
                  "name": "PROCESSED_TIMESTAMP",
                  "type": "timestamp",
                  "output_field": "RS_PROCESSED_TIMESTAMP"
                }
              ],
              "on_error": "reject",
              "transaction": "rollback_at_end",
              "timeout_seconds": 60
            }
          },
          {
            "id": "tgt_accounts",
            "type": "csv_target",
            "config": {
              "path": "target_files/m38_t1_accounts_postgres.csv",
              "strategy": "truncate_load",
              "confirm_truncate": true
            }
          },
          {
            "id": "tgt_results",
            "type": "csv_target",
            "config": {
              "path": "target_files/m38_t2_results_postgres.csv",
              "strategy": "truncate_load",
              "confirm_truncate": true
            }
          }
        ],
        "edges": [
          {
            "from": "src_customers.out",
            "to": "exp_prepare.in"
          },
          {
            "from": "exp_prepare.out",
            "to": "sp_account.in"
          },
          {
            "from": "sp_account.out",
            "to": "tgt_accounts.in"
          },
          {
            "from": "exp_prepare.out",
            "to": "sp_account_result.in"
          },
          {
            "from": "sp_account_result.out",
            "to": "tgt_results.in"
          }
        ],
        "layout": {
          "src_customers": {
            "x": 40,
            "y": 40
          },
          "exp_prepare": {
            "x": 320,
            "y": 40
          },
          "sp_account": {
            "x": 620,
            "y": 40
          },
          "tgt_accounts": {
            "x": 920,
            "y": 40
          },
          "sp_account_result": {
            "x": 620,
            "y": 200
          },
          "tgt_results": {
            "x": 920,
            "y": 200
          }
        }
      } },
  stored_procedure_mysql_sample: { label: "Sample: M38_Stored_Procedure_Test_MySQL (Stored Procedure on MySQL / MariaDB: customer account processing, OUT parameters , result set, rejected records; needs the test database objects from samples/sql and a connection named db_m38_mysql_sp_test)", spec: {
        "spec_version": "1.0",
        "mapping_id": "m_m38_stored_procedure_test_mysql",
        "name": "M38_Stored_Procedure_Test_MySQL",
        "settings": {
          "error_policy": "reject",
          "rejects_path": "target_files/m38_rejects_mysql.csv"
        },
        "nodes": [
          {
            "id": "src_customers",
            "type": "csv_source",
            "config": {
              "path": "source_files/m38_customer_accounts.csv",
              "schema": {
                "CUSTOMER_ID": "integer",
                "ACCOUNT_BALANCE": "decimal"
              }
            }
          },
          {
            "id": "exp_prepare",
            "type": "expression",
            "config": {
              "outputs": [
                {
                  "name": "CUSTOMER_ID_IN",
                  "expr": "CUSTOMER_ID",
                  "type": "integer"
                },
                {
                  "name": "CUSTOMER_NAME_IN",
                  "expr": "TRIM(CUSTOMER_NAME)",
                  "type": "string"
                },
                {
                  "name": "ACCOUNT_TYPE_IN",
                  "expr": "UPPER(ACCOUNT_TYPE)",
                  "type": "string"
                },
                {
                  "name": "BALANCE_IN",
                  "expr": "ACCOUNT_BALANCE",
                  "type": "decimal"
                }
              ]
            }
          },
          {
            "id": "sp_account",
            "type": "stored_procedure",
            "config": {
              "connection": "db_m38_mysql_sp_test",
              "schema": "dfx_sp_test",
              "procedure": "sp_process_customer_account",
              "routine_type": "procedure",
              "description": "Validates the customer, applies the account rule, returns status, message and reference and a result set",
              "parameters": [
                {
                  "name": "IN_CUSTOMER_ID",
                  "direction": "in",
                  "data_type": "int(11)",
                  "source": "field",
                  "value": "CUSTOMER_ID_IN"
                },
                {
                  "name": "IN_CUSTOMER_NAME",
                  "direction": "in",
                  "data_type": "varchar(100)",
                  "source": "field",
                  "value": "CUSTOMER_NAME_IN"
                },
                {
                  "name": "IN_ACCOUNT_TYPE",
                  "direction": "in",
                  "data_type": "varchar(20)",
                  "source": "field",
                  "value": "ACCOUNT_TYPE_IN"
                },
                {
                  "name": "IN_ACCOUNT_BALANCE",
                  "direction": "in",
                  "data_type": "decimal(14,2)",
                  "source": "field",
                  "value": "BALANCE_IN"
                },
                {
                  "name": "OUT_PROCESS_STATUS",
                  "direction": "out",
                  "data_type": "varchar(20)",
                  "output_field": "OUT_PROCESS_STATUS"
                },
                {
                  "name": "OUT_PROCESS_MESSAGE",
                  "direction": "out",
                  "data_type": "varchar(200)",
                  "output_field": "OUT_PROCESS_MESSAGE"
                },
                {
                  "name": "OUT_ACCOUNT_REFERENCE",
                  "direction": "out",
                  "data_type": "varchar(30)",
                  "output_field": "OUT_ACCOUNT_REFERENCE"
                }
              ],
              "on_error": "reject",
              "transaction": "commit_each_call",
              "result_handling": "rows",
              "result_columns": [
                {
                  "name": "CUSTOMER_ID",
                  "type": "integer",
                  "output_field": "RS_CUSTOMER_ID"
                },
                {
                  "name": "CUSTOMER_NAME",
                  "type": "string",
                  "output_field": "RS_CUSTOMER_NAME"
                },
                {
                  "name": "ACCOUNT_REFERENCE",
                  "type": "string",
                  "output_field": "RS_ACCOUNT_REFERENCE"
                },
                {
                  "name": "ACCOUNT_STATUS",
                  "type": "string",
                  "output_field": "RS_ACCOUNT_STATUS"
                },
                {
                  "name": "PROCESSED_TIMESTAMP",
                  "type": "timestamp",
                  "output_field": "RS_PROCESSED_TIMESTAMP"
                }
              ],
              "timeout_seconds": 60
            }
          },
          {
            "id": "tgt_accounts",
            "type": "csv_target",
            "config": {
              "path": "target_files/m38_t1_accounts_mysql.csv",
              "strategy": "truncate_load",
              "confirm_truncate": true
            }
          }
        ],
        "edges": [
          {
            "from": "src_customers.out",
            "to": "exp_prepare.in"
          },
          {
            "from": "exp_prepare.out",
            "to": "sp_account.in"
          },
          {
            "from": "sp_account.out",
            "to": "tgt_accounts.in"
          }
        ],
        "layout": {
          "src_customers": {
            "x": 40,
            "y": 40
          },
          "exp_prepare": {
            "x": 320,
            "y": 40
          },
          "sp_account": {
            "x": 620,
            "y": 40
          },
          "tgt_accounts": {
            "x": 920,
            "y": 40
          }
        }
      } },
  normalizer_m40_sample: { label: "Sample: M40_Normalizer_Test_Mapping (Normalizer: student scores to rows, with NULL / empty / spaces, invalid values, missing and disabled columns, groups, occurrence numbering; needs the sample files)", spec: {
  "spec_version": "1.0",
  "mapping_id": "m_m40_normalizer_test_mapping",
  "name": "M40_Normalizer_Test_Mapping",
  "settings": {
    "error_policy": "reject",
    "rejects_path": "target_files/m40_rejects.csv"
  },
  "nodes": [
    {
      "id": "src_students",
      "type": "csv_source",
      "config": {
        "path": "source_files/m40_normalizer_students.csv",
        "schema": {
          "STUDENT_ID": "integer",
          "SCORE_1": "integer",
          "SCORE_2": "integer",
          "SCORE_3": "integer"
        }
      }
    },
    {
      "id": "src_nulls",
      "type": "csv_source",
      "config": {
        "path": "source_files/m40_normalizer_edge.csv",
        "schema": {
          "STUDENT_ID": "integer"
        }
      }
    },
    {
      "id": "src_text",
      "type": "csv_source",
      "config": {
        "path": "source_files/m40_normalizer_edge.csv",
        "schema": {
          "STUDENT_ID": "integer"
        },
        "empty_as_null": false
      }
    },
    {
      "id": "src_labs",
      "type": "csv_source",
      "config": {
        "path": "source_files/m40_normalizer_labs.csv",
        "schema": {
          "STUDENT_ID": "integer",
          "SCORE_1": "integer",
          "SCORE_2": "integer",
          "SCORE_3": "integer",
          "LAB_1": "integer",
          "LAB_2": "integer"
        }
      }
    },
    {
      "id": "nrm_t01_scores",
      "type": "normalizer",
      "config": {
        "description": "Main scenario: three scores per student become three rows with ATTEMPT 1, 2, 3",
        "groups": [
          {
            "name": "SCORE",
            "output": "SCORE",
            "type": "auto",
            "enabled": true,
            "columns": [
              {
                "column": "SCORE_1",
                "occurrence": 1,
                "enabled": true
              },
              {
                "column": "SCORE_2",
                "occurrence": 2,
                "enabled": true
              },
              {
                "column": "SCORE_3",
                "occurrence": 3,
                "enabled": true
              }
            ]
          }
        ],
        "multi_group": "sequential",
        "occurrence_field": "ATTEMPT",
        "occurrence_numbering": "position",
        "null_handling": "skip",
        "empty_handling": "skip",
        "blank_handling": "as_empty",
        "empty_record": "drop",
        "missing_columns": "error",
        "on_error": "reject"
      }
    },
    {
      "id": "tgt_t01_scores",
      "type": "csv_target",
      "config": {
        "path": "target_files/m40_t01_scores.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "nrm_t02_null_emit",
      "type": "normalizer",
      "config": {
        "description": "NULL values give a row; text that is not a number is written as NULL",
        "groups": [
          {
            "name": "SCORE",
            "output": "SCORE",
            "type": "integer",
            "enabled": true,
            "columns": [
              {
                "column": "SCORE_1",
                "occurrence": 1,
                "enabled": true
              },
              {
                "column": "SCORE_2",
                "occurrence": 2,
                "enabled": true
              },
              {
                "column": "SCORE_3",
                "occurrence": 3,
                "enabled": true
              }
            ]
          }
        ],
        "multi_group": "sequential",
        "occurrence_field": "ATTEMPT",
        "occurrence_numbering": "position",
        "null_handling": "emit",
        "empty_handling": "skip",
        "blank_handling": "as_empty",
        "empty_record": "drop",
        "missing_columns": "error",
        "on_error": "null"
      }
    },
    {
      "id": "tgt_t02_null_emit",
      "type": "csv_target",
      "config": {
        "path": "target_files/m40_t02_null_emit.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "nrm_t03_keep_text",
      "type": "normalizer",
      "config": {
        "description": "Empty and spaces-only text are kept as values",
        "groups": [
          {
            "name": "SCORE",
            "output": "SCORE",
            "type": "auto",
            "enabled": true,
            "columns": [
              {
                "column": "SCORE_1",
                "occurrence": 1,
                "enabled": true
              },
              {
                "column": "SCORE_2",
                "occurrence": 2,
                "enabled": true
              },
              {
                "column": "SCORE_3",
                "occurrence": 3,
                "enabled": true
              }
            ]
          }
        ],
        "multi_group": "sequential",
        "occurrence_field": "ATTEMPT",
        "occurrence_numbering": "position",
        "null_handling": "skip",
        "empty_handling": "keep",
        "blank_handling": "as_value",
        "empty_record": "drop",
        "missing_columns": "error",
        "on_error": "reject"
      }
    },
    {
      "id": "tgt_t03_keep_text",
      "type": "csv_target",
      "config": {
        "path": "target_files/m40_t03_keep_text.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "nrm_t04_empty_null",
      "type": "normalizer",
      "config": {
        "description": "Empty and spaces-only text give a NULL row; a record without values keeps one row",
        "groups": [
          {
            "name": "SCORE",
            "output": "SCORE",
            "type": "auto",
            "enabled": true,
            "columns": [
              {
                "column": "SCORE_1",
                "occurrence": 1,
                "enabled": true
              },
              {
                "column": "SCORE_2",
                "occurrence": 2,
                "enabled": true
              },
              {
                "column": "SCORE_3",
                "occurrence": 3,
                "enabled": true
              }
            ]
          }
        ],
        "multi_group": "sequential",
        "occurrence_field": "ATTEMPT",
        "occurrence_numbering": "position",
        "null_handling": "skip",
        "empty_handling": "null",
        "blank_handling": "as_empty",
        "empty_record": "keep_one",
        "missing_columns": "error",
        "on_error": "reject"
      }
    },
    {
      "id": "tgt_t04_empty_null",
      "type": "csv_target",
      "config": {
        "path": "target_files/m40_t04_empty_null.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "nrm_t05_reject",
      "type": "normalizer",
      "config": {
        "description": "A score that is not a number rejects the whole input record",
        "groups": [
          {
            "name": "SCORE",
            "output": "SCORE",
            "type": "integer",
            "enabled": true,
            "columns": [
              {
                "column": "SCORE_1",
                "occurrence": 1,
                "enabled": true
              },
              {
                "column": "SCORE_2",
                "occurrence": 2,
                "enabled": true
              },
              {
                "column": "SCORE_3",
                "occurrence": 3,
                "enabled": true
              }
            ]
          }
        ],
        "multi_group": "sequential",
        "occurrence_field": "ATTEMPT",
        "occurrence_numbering": "position",
        "null_handling": "skip",
        "empty_handling": "skip",
        "blank_handling": "as_empty",
        "empty_record": "drop",
        "missing_columns": "error",
        "on_error": "reject"
      }
    },
    {
      "id": "tgt_t05_reject",
      "type": "csv_target",
      "config": {
        "path": "target_files/m40_t05_reject.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "nrm_t06_missing_ignore",
      "type": "normalizer",
      "config": {
        "description": "SCORE_4 does not arrive from upstream and is ignored",
        "groups": [
          {
            "name": "SCORE",
            "output": "SCORE",
            "type": "auto",
            "enabled": true,
            "columns": [
              {
                "column": "SCORE_1",
                "occurrence": 1,
                "enabled": true
              },
              {
                "column": "SCORE_2",
                "occurrence": 2,
                "enabled": true
              },
              {
                "column": "SCORE_3",
                "occurrence": 3,
                "enabled": true
              },
              {
                "column": "SCORE_4",
                "occurrence": 4,
                "enabled": true
              }
            ]
          }
        ],
        "multi_group": "sequential",
        "occurrence_field": "ATTEMPT",
        "occurrence_numbering": "position",
        "null_handling": "skip",
        "empty_handling": "skip",
        "blank_handling": "as_empty",
        "empty_record": "drop",
        "missing_columns": "ignore",
        "on_error": "reject"
      }
    },
    {
      "id": "tgt_t06_missing_ignore",
      "type": "csv_target",
      "config": {
        "path": "target_files/m40_t06_missing_ignore.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "nrm_t07_sequential",
      "type": "normalizer",
      "config": {
        "description": "Two groups expanded one after the other, with group and source column fields",
        "groups": [
          {
            "name": "SCORE",
            "output": "SCORE",
            "type": "auto",
            "enabled": true,
            "columns": [
              {
                "column": "SCORE_1",
                "occurrence": 1,
                "enabled": true
              },
              {
                "column": "SCORE_2",
                "occurrence": 2,
                "enabled": true
              },
              {
                "column": "SCORE_3",
                "occurrence": 3,
                "enabled": true
              }
            ]
          },
          {
            "name": "LAB",
            "output": "LAB",
            "type": "auto",
            "enabled": true,
            "columns": [
              {
                "column": "LAB_1",
                "occurrence": 1,
                "enabled": true
              },
              {
                "column": "LAB_2",
                "occurrence": 2,
                "enabled": true
              }
            ]
          }
        ],
        "multi_group": "sequential",
        "occurrence_field": "ATTEMPT",
        "occurrence_numbering": "position",
        "null_handling": "skip",
        "empty_handling": "skip",
        "blank_handling": "as_empty",
        "empty_record": "drop",
        "missing_columns": "error",
        "on_error": "reject",
        "group_field": "GROUP_NAME",
        "source_field": "FROM_COLUMN"
      }
    },
    {
      "id": "tgt_t07_sequential",
      "type": "csv_target",
      "config": {
        "path": "target_files/m40_t07_sequential.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "nrm_t08_aligned",
      "type": "normalizer",
      "config": {
        "description": "Two groups zipped: row k holds the k-th value of each",
        "groups": [
          {
            "name": "SCORE",
            "output": "SCORE",
            "type": "auto",
            "enabled": true,
            "columns": [
              {
                "column": "SCORE_1",
                "occurrence": 1,
                "enabled": true
              },
              {
                "column": "SCORE_2",
                "occurrence": 2,
                "enabled": true
              },
              {
                "column": "SCORE_3",
                "occurrence": 3,
                "enabled": true
              }
            ]
          },
          {
            "name": "LAB",
            "output": "LAB",
            "type": "auto",
            "enabled": true,
            "columns": [
              {
                "column": "LAB_1",
                "occurrence": 1,
                "enabled": true
              },
              {
                "column": "LAB_2",
                "occurrence": 2,
                "enabled": true
              }
            ]
          }
        ],
        "multi_group": "align",
        "occurrence_field": "ATTEMPT",
        "occurrence_numbering": "sequence",
        "null_handling": "skip",
        "empty_handling": "skip",
        "blank_handling": "as_empty",
        "empty_record": "drop",
        "missing_columns": "error",
        "on_error": "reject"
      }
    },
    {
      "id": "tgt_t08_aligned",
      "type": "csv_target",
      "config": {
        "path": "target_files/m40_t08_aligned.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "nrm_t09_disabled",
      "type": "normalizer",
      "config": {
        "description": "The LAB group and SCORE_2 are switched off, so those columns are carried over",
        "groups": [
          {
            "name": "SCORE",
            "output": "SCORE",
            "type": "auto",
            "enabled": true,
            "columns": [
              {
                "column": "SCORE_1",
                "occurrence": 1,
                "enabled": true
              },
              {
                "column": "SCORE_2",
                "occurrence": 2,
                "enabled": false
              },
              {
                "column": "SCORE_3",
                "occurrence": 3,
                "enabled": true
              }
            ]
          },
          {
            "name": "LAB",
            "output": "LAB",
            "type": "auto",
            "enabled": false,
            "columns": [
              {
                "column": "LAB_1",
                "occurrence": 1,
                "enabled": true
              },
              {
                "column": "LAB_2",
                "occurrence": 2,
                "enabled": true
              }
            ]
          }
        ],
        "multi_group": "sequential",
        "occurrence_field": "ATTEMPT",
        "occurrence_numbering": "position",
        "null_handling": "skip",
        "empty_handling": "skip",
        "blank_handling": "as_empty",
        "empty_record": "drop",
        "missing_columns": "error",
        "on_error": "reject"
      }
    },
    {
      "id": "tgt_t09_disabled",
      "type": "csv_target",
      "config": {
        "path": "target_files/m40_t09_disabled.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "nrm_t10_excluded",
      "type": "normalizer",
      "config": {
        "description": "Only STUDENT_ID is carried over",
        "groups": [
          {
            "name": "SCORE",
            "output": "SCORE",
            "type": "auto",
            "enabled": true,
            "columns": [
              {
                "column": "SCORE_1",
                "occurrence": 1,
                "enabled": true
              },
              {
                "column": "SCORE_2",
                "occurrence": 2,
                "enabled": true
              },
              {
                "column": "SCORE_3",
                "occurrence": 3,
                "enabled": true
              }
            ]
          }
        ],
        "multi_group": "sequential",
        "occurrence_field": "ATTEMPT",
        "occurrence_numbering": "position",
        "null_handling": "skip",
        "empty_handling": "skip",
        "blank_handling": "as_empty",
        "empty_record": "drop",
        "missing_columns": "error",
        "on_error": "reject",
        "keep": [
          "STUDENT_ID"
        ]
      }
    },
    {
      "id": "tgt_t10_excluded",
      "type": "csv_target",
      "config": {
        "path": "target_files/m40_t10_excluded.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "nrm_t11_reordered",
      "type": "normalizer",
      "config": {
        "description": "SCORE_3 is occurrence 1, so it leaves first",
        "groups": [
          {
            "name": "SCORE",
            "output": "SCORE",
            "type": "auto",
            "enabled": true,
            "columns": [
              {
                "column": "SCORE_3",
                "occurrence": 1,
                "enabled": true
              },
              {
                "column": "SCORE_1",
                "occurrence": 2,
                "enabled": true
              },
              {
                "column": "SCORE_2",
                "occurrence": 3,
                "enabled": true
              }
            ]
          }
        ],
        "multi_group": "sequential",
        "occurrence_field": "ATTEMPT",
        "occurrence_numbering": "position",
        "null_handling": "skip",
        "empty_handling": "skip",
        "blank_handling": "as_empty",
        "empty_record": "drop",
        "missing_columns": "error",
        "on_error": "reject"
      }
    },
    {
      "id": "tgt_t11_reordered",
      "type": "csv_target",
      "config": {
        "path": "target_files/m40_t11_reordered.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "nrm_t12_position",
      "type": "normalizer",
      "config": {
        "description": "Custom occurrence numbers 10, 20, 30 stay with their column",
        "groups": [
          {
            "name": "SCORE",
            "output": "SCORE",
            "type": "auto",
            "enabled": true,
            "columns": [
              {
                "column": "SCORE_1",
                "occurrence": 10,
                "enabled": true
              },
              {
                "column": "SCORE_2",
                "occurrence": 20,
                "enabled": true
              },
              {
                "column": "SCORE_3",
                "occurrence": 30,
                "enabled": true
              }
            ]
          }
        ],
        "multi_group": "sequential",
        "occurrence_field": "ATTEMPT",
        "occurrence_numbering": "position",
        "null_handling": "skip",
        "empty_handling": "skip",
        "blank_handling": "as_empty",
        "empty_record": "drop",
        "missing_columns": "error",
        "on_error": "reject"
      }
    },
    {
      "id": "tgt_t12_position",
      "type": "csv_target",
      "config": {
        "path": "target_files/m40_t12_position.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "nrm_t13_sequence",
      "type": "normalizer",
      "config": {
        "description": "The same columns numbered 1, 2, 3 over the values actually written",
        "groups": [
          {
            "name": "SCORE",
            "output": "SCORE",
            "type": "auto",
            "enabled": true,
            "columns": [
              {
                "column": "SCORE_1",
                "occurrence": 10,
                "enabled": true
              },
              {
                "column": "SCORE_2",
                "occurrence": 20,
                "enabled": true
              },
              {
                "column": "SCORE_3",
                "occurrence": 30,
                "enabled": true
              }
            ]
          }
        ],
        "multi_group": "sequential",
        "occurrence_field": "ATTEMPT",
        "occurrence_numbering": "sequence",
        "null_handling": "skip",
        "empty_handling": "skip",
        "blank_handling": "as_empty",
        "empty_record": "drop",
        "missing_columns": "error",
        "on_error": "reject"
      }
    },
    {
      "id": "tgt_t13_sequence",
      "type": "csv_target",
      "config": {
        "path": "target_files/m40_t13_sequence.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    }
  ],
  "edges": [
    {
      "from": "src_students.out",
      "to": "nrm_t01_scores.in"
    },
    {
      "from": "nrm_t01_scores.out",
      "to": "tgt_t01_scores.in"
    },
    {
      "from": "src_nulls.out",
      "to": "nrm_t02_null_emit.in"
    },
    {
      "from": "nrm_t02_null_emit.out",
      "to": "tgt_t02_null_emit.in"
    },
    {
      "from": "src_text.out",
      "to": "nrm_t03_keep_text.in"
    },
    {
      "from": "nrm_t03_keep_text.out",
      "to": "tgt_t03_keep_text.in"
    },
    {
      "from": "src_text.out",
      "to": "nrm_t04_empty_null.in"
    },
    {
      "from": "nrm_t04_empty_null.out",
      "to": "tgt_t04_empty_null.in"
    },
    {
      "from": "src_nulls.out",
      "to": "nrm_t05_reject.in"
    },
    {
      "from": "nrm_t05_reject.out",
      "to": "tgt_t05_reject.in"
    },
    {
      "from": "src_students.out",
      "to": "nrm_t06_missing_ignore.in"
    },
    {
      "from": "nrm_t06_missing_ignore.out",
      "to": "tgt_t06_missing_ignore.in"
    },
    {
      "from": "src_labs.out",
      "to": "nrm_t07_sequential.in"
    },
    {
      "from": "nrm_t07_sequential.out",
      "to": "tgt_t07_sequential.in"
    },
    {
      "from": "src_labs.out",
      "to": "nrm_t08_aligned.in"
    },
    {
      "from": "nrm_t08_aligned.out",
      "to": "tgt_t08_aligned.in"
    },
    {
      "from": "src_labs.out",
      "to": "nrm_t09_disabled.in"
    },
    {
      "from": "nrm_t09_disabled.out",
      "to": "tgt_t09_disabled.in"
    },
    {
      "from": "src_students.out",
      "to": "nrm_t10_excluded.in"
    },
    {
      "from": "nrm_t10_excluded.out",
      "to": "tgt_t10_excluded.in"
    },
    {
      "from": "src_students.out",
      "to": "nrm_t11_reordered.in"
    },
    {
      "from": "nrm_t11_reordered.out",
      "to": "tgt_t11_reordered.in"
    },
    {
      "from": "src_nulls.out",
      "to": "nrm_t12_position.in"
    },
    {
      "from": "nrm_t12_position.out",
      "to": "tgt_t12_position.in"
    },
    {
      "from": "src_nulls.out",
      "to": "nrm_t13_sequence.in"
    },
    {
      "from": "nrm_t13_sequence.out",
      "to": "tgt_t13_sequence.in"
    }
  ],
  "layout": {
    "src_students": {
      "x": 40,
      "y": 40
    },
    "src_nulls": {
      "x": 40,
      "y": 370
    },
    "src_text": {
      "x": 40,
      "y": 700
    },
    "src_labs": {
      "x": 40,
      "y": 1030
    },
    "nrm_t01_scores": {
      "x": 320,
      "y": 40
    },
    "tgt_t01_scores": {
      "x": 600,
      "y": 40
    },
    "nrm_t02_null_emit": {
      "x": 320,
      "y": 140
    },
    "tgt_t02_null_emit": {
      "x": 600,
      "y": 140
    },
    "nrm_t03_keep_text": {
      "x": 320,
      "y": 240
    },
    "tgt_t03_keep_text": {
      "x": 600,
      "y": 240
    },
    "nrm_t04_empty_null": {
      "x": 320,
      "y": 340
    },
    "tgt_t04_empty_null": {
      "x": 600,
      "y": 340
    },
    "nrm_t05_reject": {
      "x": 320,
      "y": 440
    },
    "tgt_t05_reject": {
      "x": 600,
      "y": 440
    },
    "nrm_t06_missing_ignore": {
      "x": 320,
      "y": 540
    },
    "tgt_t06_missing_ignore": {
      "x": 600,
      "y": 540
    },
    "nrm_t07_sequential": {
      "x": 320,
      "y": 640
    },
    "tgt_t07_sequential": {
      "x": 600,
      "y": 640
    },
    "nrm_t08_aligned": {
      "x": 320,
      "y": 740
    },
    "tgt_t08_aligned": {
      "x": 600,
      "y": 740
    },
    "nrm_t09_disabled": {
      "x": 320,
      "y": 840
    },
    "tgt_t09_disabled": {
      "x": 600,
      "y": 840
    },
    "nrm_t10_excluded": {
      "x": 320,
      "y": 940
    },
    "tgt_t10_excluded": {
      "x": 600,
      "y": 940
    },
    "nrm_t11_reordered": {
      "x": 320,
      "y": 1040
    },
    "tgt_t11_reordered": {
      "x": 600,
      "y": 1040
    },
    "nrm_t12_position": {
      "x": 320,
      "y": 1140
    },
    "tgt_t12_position": {
      "x": 600,
      "y": 1140
    },
    "nrm_t13_sequence": {
      "x": 320,
      "y": 1240
    },
    "tgt_t13_sequence": {
      "x": 600,
      "y": 1240
    }
  }
} },
};
