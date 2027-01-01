# The dashboard runs the same files as the chargeback CLI, so the two cannot disagree.
# Each query expects _from and _to; the workbook sets them from its time picker.

locals {
  queries_dir = "${path.module}/../../../../queries"

  workbook_sections = [
    {
      file          = "tokens-by-team.kql"
      title         = "Tokens by team"
      visualization = "barchart"
      chart = {
        xAxis = "Team"
        yAxis = ["PromptTokens", "CompletionTokens"]
      }
    },
    { file = "tokens-by-app.kql", title = "Tokens by app", visualization = "table", chart = null },
    { file = "tokens-by-model.kql", title = "Prompt and completion tokens by model", visualization = "table", chart = null },
    { file = "throttling.kql", title = "Refused requests by limit", visualization = "table", chart = null },
    { file = "chargeback-monthly.kql", title = "Chargeback detail", visualization = "table", chart = null },
  ]
}

resource "random_uuid" "workbook" {}

resource "azurerm_application_insights_workbook" "usage" {
  name                = random_uuid.workbook.result
  resource_group_name = azurerm_resource_group.lab.name
  location            = azurerm_resource_group.lab.location
  display_name        = "AI token usage by team"
  description         = "Who spends how many tokens. Built from the queries in the repository."
  # The provider rejects uppercase letters here.
  source_id = lower(azurerm_log_analytics_workspace.logs.id)
  tags      = local.tags

  data_json = jsonencode({
    version             = "Notebook/1.0"
    fallbackResourceIds = [azurerm_log_analytics_workspace.logs.id]
    items = concat(
      [
        {
          type = 1
          name = "intro"
          content = {
            json = "# AI token usage by team\n\nToken counts from the gateway logs, not money and not an invoice. **CallsWithoutTokens** counts calls whose token usage was never logged, for example a broken stream, so real usage may be higher."
          }
        },
        {
          type = 9
          name = "period"
          content = {
            version      = "KqlParameterItem/1.0"
            style        = "pills"
            queryType    = 0
            resourceType = "microsoft.operationalinsights/workspaces"
            parameters = [{
              id         = "00000000-0000-0000-0000-000000000001"
              version    = "KqlParameterItem/1.0"
              name       = "TimeRange"
              label      = "Period"
              type       = 4
              isRequired = true
              value      = { durationMs = 2592000000 }
              typeSettings = {
                allowCustom      = true
                selectableValues = [for days in [1, 7, 30, 90] : { durationMs = days * 86400000 }]
              }
            }]
          }
        },
      ],
      [for section in local.workbook_sections : {
        type = 3
        name = trimsuffix(section.file, ".kql")
        content = merge(
          {
            version = "KqlItem/1.0"
            title   = section.title
            size    = 0
            query = join("\n", [
              "let _from = {TimeRange:start};",
              "let _to = {TimeRange:end};",
              file("${local.queries_dir}/${section.file}"),
            ])
            queryType     = 0
            resourceType  = "microsoft.operationalinsights/workspaces"
            visualization = section.visualization
            # 0 means "set in query": the query filters on _from and _to itself.
            timeContext = { durationMs = 0 }
          },
          section.chart == null ? {} : { chartSettings = section.chart },
        )
      }],
    )
  })
}
