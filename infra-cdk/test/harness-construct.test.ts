import * as cdk from "aws-cdk-lib"
import { Match, Template } from "aws-cdk-lib/assertions"
import { HarnessConstruct } from "../lib/harness-construct"
import { AppConfig } from "../lib/utils/config-manager"

function synth(): Template {
  const app = new cdk.App()
  const stack = new cdk.Stack(app, "TestStack")
  const config = { stack_name_base: "test-stack" } as AppConfig
  new HarnessConstruct(stack, "Harness", { config })
  return Template.fromStack(stack)
}

describe("HarnessConstruct", () => {
  const template = synth()

  test("creates the single harness table with PK/SK keys", () => {
    template.resourceCountIs("AWS::DynamoDB::Table", 1)
    template.hasResourceProperties("AWS::DynamoDB::Table", {
      TableName: "test-stack-harness",
      BillingMode: "PAY_PER_REQUEST",
      KeySchema: [
        { AttributeName: "PK", KeyType: "HASH" },
        { AttributeName: "SK", KeyType: "RANGE" },
      ],
    })
  })

  test("has point-in-time recovery and encryption on", () => {
    template.hasResourceProperties("AWS::DynamoDB::Table", {
      PointInTimeRecoverySpecification: { PointInTimeRecoveryEnabled: true },
      SSESpecification: { SSEEnabled: true },
    })
  })

  test("has GSI1 for listing projects", () => {
    template.hasResourceProperties("AWS::DynamoDB::Table", {
      GlobalSecondaryIndexes: [
        {
          IndexName: "GSI1",
          KeySchema: [
            { AttributeName: "GSI1PK", KeyType: "HASH" },
            { AttributeName: "GSI1SK", KeyType: "RANGE" },
          ],
          Projection: { ProjectionType: "ALL" },
        },
      ],
    })
  })

  test("publishes the table name to SSM", () => {
    template.hasResourceProperties("AWS::SSM::Parameter", {
      Name: "/test-stack/harness-table-name",
      Type: "String",
      Value: { Ref: Match.stringLikeRegexp("HarnessTable") },
    })
  })
})
