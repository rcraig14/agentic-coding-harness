import * as cdk from "aws-cdk-lib"
import * as dynamodb from "aws-cdk-lib/aws-dynamodb"
import * as ssm from "aws-cdk-lib/aws-ssm"
import { Construct } from "constructs"
import { AppConfig } from "./utils/config-manager"

export interface HarnessConstructProps {
  config: AppConfig
}

/**
 * Harness infrastructure: the single-table store for projects, repos, work
 * items and stage events.
 *
 * Key layout and access patterns: docs/HARNESS_DATA_MODEL.md.
 * Domain code that reads and writes it: infra-cdk/lambdas/harness-core.
 */
export class HarnessConstruct extends Construct {
  public static readonly GSI1_NAME = "GSI1"

  public readonly table: dynamodb.Table
  public readonly tableNameParameter: ssm.StringParameter

  constructor(scope: Construct, id: string, props: HarnessConstructProps) {
    super(scope, id)

    const { config } = props

    this.table = new dynamodb.Table(this, "HarnessTable", {
      tableName: `${config.stack_name_base}-harness`,
      partitionKey: { name: "PK", type: dynamodb.AttributeType.STRING },
      sortKey: { name: "SK", type: dynamodb.AttributeType.STRING },
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      pointInTimeRecoverySpecification: {
        pointInTimeRecoveryEnabled: true,
      },
      encryption: dynamodb.TableEncryption.AWS_MANAGED,
      // Matches the rest of the template (feedback table, user pool). Change to
      // RETAIN before putting real project data in it.
      removalPolicy: cdk.RemovalPolicy.DESTROY,
    })

    // GSI1: list all projects by name (GSI1PK=PROJECTS, GSI1SK=<lower(name)>#<id>)
    this.table.addGlobalSecondaryIndex({
      indexName: HarnessConstruct.GSI1_NAME,
      partitionKey: { name: "GSI1PK", type: dynamodb.AttributeType.STRING },
      sortKey: { name: "GSI1SK", type: dynamodb.AttributeType.STRING },
      projectionType: dynamodb.ProjectionType.ALL,
    })

    this.tableNameParameter = new ssm.StringParameter(this, "HarnessTableNameParam", {
      parameterName: `/${config.stack_name_base}/harness-table-name`,
      stringValue: this.table.tableName,
      description: "Harness DynamoDB table name (projects, repos, work items, stage events)",
    })
  }
}
