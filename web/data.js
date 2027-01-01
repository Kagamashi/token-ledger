// Generated from prices/*.yaml by scripts/build_web_data.py. Do not edit.
// Every price here is a hypothesis, not a quote.
export default {
  "hours_per_month": 730,
  "deployment_types": {
    "global": [
      "GlobalProvisionedManaged",
      "GlobalStandard"
    ],
    "data-zone": [
      "DataZoneProvisionedManaged",
      "DataZoneStandard"
    ],
    "regional": [
      "ProvisionedManaged",
      "Standard"
    ]
  },
  "token_prices": {
    "source": {
      "docs": "https://learn.microsoft.com/en-us/rest/api/cost-management/retail-prices/azure-retail-prices",
      "region": "swedencentral",
      "fetched_at": "2027-01-01",
      "currency": "USD"
    },
    "meters": [
      {
        "model": "gpt-5.4-mini",
        "deployment_type": "GlobalStandard",
        "token_type": "input",
        "unit_price": "0.75",
        "tokens_per_unit": 1000000
      },
      {
        "model": "gpt-5.4-mini",
        "deployment_type": "GlobalStandard",
        "token_type": "cached_input",
        "unit_price": "0.075",
        "tokens_per_unit": 1000000
      },
      {
        "model": "gpt-5.4-mini",
        "deployment_type": "GlobalStandard",
        "token_type": "output",
        "unit_price": "4.5",
        "tokens_per_unit": 1000000
      },
      {
        "model": "gpt-4.1",
        "deployment_type": "GlobalStandard",
        "token_type": "input",
        "unit_price": "0.002",
        "tokens_per_unit": 1000
      },
      {
        "model": "gpt-4.1",
        "deployment_type": "GlobalStandard",
        "token_type": "cached_input",
        "unit_price": "0.0005",
        "tokens_per_unit": 1000
      },
      {
        "model": "gpt-4.1",
        "deployment_type": "GlobalStandard",
        "token_type": "output",
        "unit_price": "0.008",
        "tokens_per_unit": 1000
      },
      {
        "model": "gpt-4.1-mini",
        "deployment_type": "GlobalStandard",
        "token_type": "input",
        "unit_price": "0.0004",
        "tokens_per_unit": 1000
      },
      {
        "model": "gpt-4.1-mini",
        "deployment_type": "GlobalStandard",
        "token_type": "cached_input",
        "unit_price": "0.0001",
        "tokens_per_unit": 1000
      },
      {
        "model": "gpt-4.1-mini",
        "deployment_type": "GlobalStandard",
        "token_type": "output",
        "unit_price": "0.0016",
        "tokens_per_unit": 1000
      },
      {
        "model": "gpt-5.4-mini",
        "deployment_type": "DataZoneStandard",
        "token_type": "input",
        "unit_price": "0.825",
        "tokens_per_unit": 1000000
      },
      {
        "model": "gpt-5.4-mini",
        "deployment_type": "DataZoneStandard",
        "token_type": "cached_input",
        "unit_price": "0.0825",
        "tokens_per_unit": 1000000
      },
      {
        "model": "gpt-5.4-mini",
        "deployment_type": "DataZoneStandard",
        "token_type": "output",
        "unit_price": "4.95",
        "tokens_per_unit": 1000000
      },
      {
        "model": "gpt-5.2",
        "deployment_type": "GlobalStandard",
        "token_type": "input",
        "unit_price": "1.75",
        "tokens_per_unit": 1000000
      },
      {
        "model": "gpt-5.2",
        "deployment_type": "GlobalStandard",
        "token_type": "cached_input",
        "unit_price": "0.175",
        "tokens_per_unit": 1000000
      },
      {
        "model": "gpt-5.2",
        "deployment_type": "GlobalStandard",
        "token_type": "output",
        "unit_price": "14.0",
        "tokens_per_unit": 1000000
      },
      {
        "model": "gpt-5.2",
        "deployment_type": "DataZoneStandard",
        "token_type": "input",
        "unit_price": "1.925",
        "tokens_per_unit": 1000000
      },
      {
        "model": "gpt-5.2",
        "deployment_type": "DataZoneStandard",
        "token_type": "cached_input",
        "unit_price": "0.1925",
        "tokens_per_unit": 1000000
      },
      {
        "model": "gpt-5.2",
        "deployment_type": "DataZoneStandard",
        "token_type": "output",
        "unit_price": "15.4",
        "tokens_per_unit": 1000000
      },
      {
        "model": "gpt-4.1",
        "deployment_type": "DataZoneStandard",
        "token_type": "input",
        "unit_price": "0.0022",
        "tokens_per_unit": 1000
      },
      {
        "model": "gpt-4.1",
        "deployment_type": "DataZoneStandard",
        "token_type": "cached_input",
        "unit_price": "0.00055",
        "tokens_per_unit": 1000
      },
      {
        "model": "gpt-4.1",
        "deployment_type": "DataZoneStandard",
        "token_type": "output",
        "unit_price": "0.0088",
        "tokens_per_unit": 1000
      },
      {
        "model": "gpt-4.1",
        "deployment_type": "Standard",
        "token_type": "input",
        "unit_price": "0.00242",
        "tokens_per_unit": 1000
      },
      {
        "model": "gpt-4.1",
        "deployment_type": "Standard",
        "token_type": "cached_input",
        "unit_price": "0.000605",
        "tokens_per_unit": 1000
      },
      {
        "model": "gpt-4.1",
        "deployment_type": "Standard",
        "token_type": "output",
        "unit_price": "0.00968",
        "tokens_per_unit": 1000
      },
      {
        "model": "gpt-4.1-mini",
        "deployment_type": "DataZoneStandard",
        "token_type": "input",
        "unit_price": "0.00044",
        "tokens_per_unit": 1000
      },
      {
        "model": "gpt-4.1-mini",
        "deployment_type": "DataZoneStandard",
        "token_type": "cached_input",
        "unit_price": "0.00011",
        "tokens_per_unit": 1000
      },
      {
        "model": "gpt-4.1-mini",
        "deployment_type": "DataZoneStandard",
        "token_type": "output",
        "unit_price": "0.00176",
        "tokens_per_unit": 1000
      },
      {
        "model": "gpt-4.1-mini",
        "deployment_type": "Standard",
        "token_type": "input",
        "unit_price": "0.000484",
        "tokens_per_unit": 1000
      },
      {
        "model": "gpt-4.1-mini",
        "deployment_type": "Standard",
        "token_type": "cached_input",
        "unit_price": "0.000121",
        "tokens_per_unit": 1000
      },
      {
        "model": "gpt-4.1-mini",
        "deployment_type": "Standard",
        "token_type": "output",
        "unit_price": "0.001936",
        "tokens_per_unit": 1000
      }
    ]
  },
  "ptu_rates": {
    "source": {
      "docs": "https://learn.microsoft.com/en-us/rest/api/cost-management/retail-prices/azure-retail-prices",
      "region": "swedencentral",
      "fetched_at": "2027-01-01",
      "currency": "USD"
    },
    "rates": [
      {
        "deployment": "global",
        "term": "hourly",
        "price": "1.0",
        "hourly": "1.00"
      },
      {
        "deployment": "global",
        "term": "1-month",
        "price": "260",
        "hourly": "0.3562"
      },
      {
        "deployment": "global",
        "term": "1-year",
        "price": "2652",
        "hourly": "0.3027"
      },
      {
        "deployment": "data-zone",
        "term": "hourly",
        "price": "1.2",
        "hourly": "1.20"
      },
      {
        "deployment": "data-zone",
        "term": "1-month",
        "price": "312",
        "hourly": "0.4274"
      },
      {
        "deployment": "data-zone",
        "term": "1-year",
        "price": "3180",
        "hourly": "0.3630"
      },
      {
        "deployment": "regional",
        "term": "hourly",
        "price": "2.36",
        "hourly": "2.36"
      },
      {
        "deployment": "regional",
        "term": "1-month",
        "price": "338",
        "hourly": "0.4630"
      },
      {
        "deployment": "regional",
        "term": "1-year",
        "price": "3444",
        "hourly": "0.3932"
      }
    ]
  },
  "ptu_models": {
    "source": {
      "docs": "https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/provisioned-throughput-sizing",
      "accessed_at": "2027-01-01",
      "note": "Transcribed by hand from the \"Deployment parameters and throughput values by model\" table. Re-check on every refresh: Microsoft revises these constants when models change, and a stale ratio silently skews every break-even result. max_prompt_tokens comes from the note above that table: provisioned deployments of these models reject longer prompts unless a spillover deployment exists."
    },
    "models": [
      {
        "model": "gpt-5.4-mini",
        "version": "2026-03-17",
        "input_tpm_per_ptu": 7900,
        "output_to_input_ratio": 6,
        "deployment_types": {
          "GlobalProvisionedManaged": {
            "minimum_ptu": 15,
            "scale_increment": 5
          },
          "DataZoneProvisionedManaged": {
            "minimum_ptu": 15,
            "scale_increment": 5
          },
          "ProvisionedManaged": {
            "minimum_ptu": 25,
            "scale_increment": 25
          }
        }
      },
      {
        "model": "gpt-5.2",
        "version": "2025-12-11",
        "input_tpm_per_ptu": 3400,
        "output_to_input_ratio": 8,
        "deployment_types": {
          "GlobalProvisionedManaged": {
            "minimum_ptu": 15,
            "scale_increment": 5
          },
          "DataZoneProvisionedManaged": {
            "minimum_ptu": 15,
            "scale_increment": 5
          },
          "ProvisionedManaged": {
            "minimum_ptu": 50,
            "scale_increment": 50
          }
        }
      },
      {
        "model": "gpt-4.1",
        "version": "2025-04-14",
        "input_tpm_per_ptu": 3000,
        "output_to_input_ratio": 4,
        "max_prompt_tokens": 128000,
        "deployment_types": {
          "GlobalProvisionedManaged": {
            "minimum_ptu": 15,
            "scale_increment": 5
          },
          "DataZoneProvisionedManaged": {
            "minimum_ptu": 15,
            "scale_increment": 5
          },
          "ProvisionedManaged": {
            "minimum_ptu": 50,
            "scale_increment": 50
          }
        }
      },
      {
        "model": "gpt-4.1-mini",
        "version": "2025-04-14",
        "input_tpm_per_ptu": 14900,
        "output_to_input_ratio": 4,
        "max_prompt_tokens": 128000,
        "deployment_types": {
          "GlobalProvisionedManaged": {
            "minimum_ptu": 15,
            "scale_increment": 5
          },
          "DataZoneProvisionedManaged": {
            "minimum_ptu": 15,
            "scale_increment": 5
          },
          "ProvisionedManaged": {
            "minimum_ptu": 25,
            "scale_increment": 25
          }
        }
      },
      {
        "model": "gpt-4.1-nano",
        "version": "2025-04-14",
        "input_tpm_per_ptu": 59400,
        "output_to_input_ratio": 4,
        "max_prompt_tokens": 128000,
        "deployment_types": {
          "GlobalProvisionedManaged": {
            "minimum_ptu": 15,
            "scale_increment": 5
          },
          "DataZoneProvisionedManaged": {
            "minimum_ptu": 15,
            "scale_increment": 5
          },
          "ProvisionedManaged": {
            "minimum_ptu": 25,
            "scale_increment": 25
          }
        }
      },
      {
        "model": "gpt-5",
        "version": "2025-08-07",
        "input_tpm_per_ptu": 4750,
        "output_to_input_ratio": 8,
        "deployment_types": {
          "GlobalProvisionedManaged": {
            "minimum_ptu": 15,
            "scale_increment": 5
          },
          "DataZoneProvisionedManaged": {
            "minimum_ptu": 15,
            "scale_increment": 5
          },
          "ProvisionedManaged": {
            "minimum_ptu": 50,
            "scale_increment": 50
          }
        }
      },
      {
        "model": "gpt-5-mini",
        "version": "2025-08-07",
        "input_tpm_per_ptu": 23750,
        "output_to_input_ratio": 8,
        "deployment_types": {
          "GlobalProvisionedManaged": {
            "minimum_ptu": 15,
            "scale_increment": 5
          },
          "DataZoneProvisionedManaged": {
            "minimum_ptu": 15,
            "scale_increment": 5
          },
          "ProvisionedManaged": {
            "minimum_ptu": 25,
            "scale_increment": 25
          }
        }
      },
      {
        "model": "gpt-4o",
        "version": "2024-08-06",
        "input_tpm_per_ptu": 2500,
        "output_to_input_ratio": 4,
        "deployment_types": {
          "GlobalProvisionedManaged": {
            "minimum_ptu": 15,
            "scale_increment": 5
          },
          "DataZoneProvisionedManaged": {
            "minimum_ptu": 15,
            "scale_increment": 5
          },
          "ProvisionedManaged": {
            "minimum_ptu": 50,
            "scale_increment": 50
          }
        }
      }
    ]
  }
};
