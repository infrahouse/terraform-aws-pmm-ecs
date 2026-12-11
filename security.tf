# IAM policy document for EC2 instance
data "aws_iam_policy_document" "pmm_instance" {
  statement {
    effect = "Allow"
    actions = [
      "logs:CreateLogGroup",
      "logs:CreateLogStream",
      "logs:PutLogEvents"
    ]
    resources = [
      "arn:aws:logs:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}:log-group:${local.cloudwatch_log_group}:*"
    ]
  }

  statement {
    effect = "Allow"
    actions = [
      "secretsmanager:GetSecretValue"
    ]
    resources = [
      module.admin_password_secret.secret_arn
    ]
  }

  statement {
    effect = "Allow"
    actions = [
      "cloudwatch:PutMetricData"
    ]
    resources = ["*"]
  }
}

# IAM policy for EC2 instance
resource "aws_iam_policy" "pmm_instance" {
  name_prefix = "${local.service_name}-instance-"
  description = "IAM policy for PMM EC2 instance"

  policy = data.aws_iam_policy_document.pmm_instance.json

  tags = local.common_tags
}

# Note: IAM role policy attachment is now handled in ec2.tf
# The aws_iam_role_policy_attachment.pmm_custom resource attaches this policy

# Allow PMM to access RDS instances on port 5432 (PostgreSQL)
resource "aws_security_group_rule" "pmm_to_rds_postgres" {
  count = length(var.rds_security_group_ids)

  type                     = "ingress"
  from_port                = 5432
  to_port                  = 5432
  protocol                 = "tcp"
  source_security_group_id = aws_security_group.pmm_instance.id
  security_group_id        = var.rds_security_group_ids[count.index]
  description              = "Allow PMM server to connect to PostgreSQL"
}

# Allow PMM to access RDS/MySQL instances on port 3306 (MySQL)
resource "aws_security_group_rule" "pmm_to_rds_mysql" {
  count = length(var.rds_security_group_ids)

  type                     = "ingress"
  from_port                = 3306
  to_port                  = 3306
  protocol                 = "tcp"
  source_security_group_id = aws_security_group.pmm_instance.id
  security_group_id        = var.rds_security_group_ids[count.index]
  description              = "Allow PMM server to connect to MySQL"
}

# Generate random admin password.
# The Grafana in percona/pmm-server:3 (12.4.14 and later) refuses a password without an uppercase letter, a lowercase
# letter, a digit and a symbol, and set-pmm-password then fails. The symbols are "." and "_" only: the password goes
# unquoted through `source /etc/pmm-server.env` (no "~"), as the argument of change-admin-password (no leading "-"),
# and unencoded into the reconciler's https://admin:<password>@<host> (no "@", ":", "/", "%", "#" or "?").
# ignore_changes keeps the password of a deployment made before these rules: a new password would change the secret,
# while PMM keeps the old one, because set-pmm-password runs only once on an instance.
resource "random_password" "admin" {
  length           = 32
  special          = true
  override_special = "._"
  min_upper        = 1
  min_lower        = 1
  min_numeric      = 1
  min_special      = 1

  lifecycle {
    ignore_changes = [special, override_special, min_upper, min_lower, min_numeric, min_special]
  }
}

# Admin password secret using InfraHouse secret module
module "admin_password_secret" {
  source  = "registry.infrahouse.com/infrahouse/secret/aws"
  version = "1.1.1"

  secret_name        = "${local.service_name_uid}-admin-password"
  secret_description = "PMM admin password for ${local.service_name}"
  secret_value       = random_password.admin.result
  environment        = var.environment

  readers = concat(
    var.secret_readers,
    [
      aws_iam_role.pmm_instance.arn,
    ],
    local.create_reconciler ? [
      module.pmm_reconciler[0].lambda_role_arn,
    ] : []
  )

  tags = local.common_tags
}
