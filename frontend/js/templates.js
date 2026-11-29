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
    "rejects_path": "out/customer_rejects.csv"
  },
  "nodes": [
    {
      "id": "src_customers",
      "type": "csv_source",
      "config": {
        "path": "customers.csv",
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
        "path": "out/active_customers.csv",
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
    "rejects_path": "out/orders_report_rejects.csv"
  },
  "nodes": [
    {
      "id": "src_orders",
      "type": "csv_source",
      "config": {
        "path": "orders.csv",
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
        "path": "customers.csv",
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
        "path": "out/customer_totals.csv",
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
    "rejects_path": "out/customer_keys_rejects.csv"
  },
  "nodes": [
    {
      "id": "src_customers",
      "type": "csv_source",
      "config": {
        "path": "customers.csv",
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
        "path": "out/customers_keyed.csv",
        "strategy": "truncate_load",
        "confirm_truncate": true
      }
    },
    {
      "id": "tgt_null_rows",
      "type": "csv_target",
      "config": {
        "path": "out/customers_null_rows.csv",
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
      "rejects_path": "out/orders_pivot_rejects.csv"
    },
    "nodes": [
      {
        "id": "src_orders",
        "type": "csv_source",
        "config": {
          "path": "orders.csv",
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
          "path": "out/orders_by_status.csv",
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
          "path": "out/orders_long.csv",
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
        "path": "customers.csv",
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
};
