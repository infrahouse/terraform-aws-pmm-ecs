"""Pytest configuration and helpers for PMM ECS module tests."""

import logging
from textwrap import dedent

from infrahouse_core.logging import setup_logging

LOG = logging.getLogger(__name__)
TERRAFORM_ROOT_DIR = "test_data"

setup_logging(LOG, debug=True, debug_botocore=False)


def configure_postgres_via_ssm(
    instance_id,
    aws_region,
    test_role_arn,
    db_host,
    db_port,
    db_name,
    db_user,
    db_password,
):
    """
    Configure PostgreSQL for PMM using SSM commands executed on an EC2 instance in the VPC.

    :param instance_id: EC2 instance ID of the PMM server
    :param aws_region: AWS region
    :param test_role_arn: IAM role ARN to assume (optional)
    :param db_host: PostgreSQL hostname
    :param db_port: PostgreSQL port
    :param db_name: PostgreSQL database name
    :param db_user: PostgreSQL username
    :param db_password: PostgreSQL password
    """
    from infrahouse_core.aws.ec2_instance import EC2Instance

    LOG.info("=" * 80)
    LOG.info("Configuring PostgreSQL via SSM from PMM EC2 instance")
    LOG.info("=" * 80)

    # Create EC2Instance to access the PMM instance
    instance = EC2Instance(
        instance_id=instance_id, region=aws_region, role_arn=test_role_arn
    )
    LOG.info("Using EC2 instance: %s", instance.instance_id)

    # Install python3-psycopg2 via apt (Ubuntu Noble uses PEP 668)
    LOG.info("Installing python3-psycopg2 on EC2 instance...")
    install_cmd = dedent(
        """
        set -e
        export DEBIAN_FRONTEND=noninteractive
        sudo -E apt-get update -qq 2>&1 || true
        sudo -E apt-get install -y -qq python3-psycopg2 2>&1 || true
        echo "Installation complete"
    """
    ).strip()

    exit_code, stdout, stderr = instance.execute_command(
        install_cmd, execution_timeout=300
    )

    # Check if installation was actually successful by looking for the success message
    if "Installation complete" not in stdout:
        LOG.error("Failed to install python3-psycopg2")
        LOG.error("STDOUT: %s", stdout)
        LOG.error("STDERR: %s", stderr)
        raise RuntimeError(
            f"Installation failed - 'Installation complete' marker not found"
        )

    LOG.info("python3-psycopg2 installed")

    # Create Python script to configure PostgreSQL
    python_script = dedent(
        f"""
        import sys
        import psycopg2

        print("Connecting to PostgreSQL at {db_host}:{db_port}...")
        try:
            conn = psycopg2.connect(
                host='{db_host}',
                port={db_port},
                database='{db_name}',
                user='{db_user}',
                password='{db_password}',
                sslmode='require',
                connect_timeout=30
            )
            conn.autocommit = True
            cursor = conn.cursor()

            # Check shared_preload_libraries
            print("Checking shared_preload_libraries configuration...")
            cursor.execute("SHOW shared_preload_libraries;")
            shared_preload = cursor.fetchone()[0]
            print(f"  shared_preload_libraries = {{shared_preload}}")

            if 'pg_stat_statements' not in shared_preload:
                print("ERROR: pg_stat_statements is NOT in shared_preload_libraries!")
                print(f"  Current value: {{shared_preload}}")
                print("")
                print("To fix this for RDS PostgreSQL:")
                print("  1. Create a custom DB parameter group")
                print("  2. Set: shared_preload_libraries = 'pg_stat_statements'")
                print("  3. Assign the parameter group to the RDS instance")
                print("  4. Reboot the RDS instance")
                sys.exit(1)

            # Enable pg_stat_statements extension
            print("Enabling pg_stat_statements extension...")
            cursor.execute("CREATE EXTENSION IF NOT EXISTS pg_stat_statements;")
            print("pg_stat_statements extension enabled")

            # Grant rds_superuser role
            print("Granting rds_superuser role to {db_user}...")
            cursor.execute("GRANT rds_superuser TO {db_user};")
            print("rds_superuser role granted")

            # Verify extension
            cursor.execute("SELECT * FROM pg_extension WHERE extname = 'pg_stat_statements';")
            if cursor.fetchone():
                print("pg_stat_statements extension is installed and ready")
            else:
                print("ERROR: pg_stat_statements extension verification failed!")
                sys.exit(1)

            # Verify role
            cursor.execute("SELECT pg_has_role('{db_user}', 'rds_superuser', 'member');")
            has_role = cursor.fetchone()[0]
            if has_role:
                print("User {db_user} has rds_superuser role")
            else:
                print("ERROR: User {db_user} does NOT have rds_superuser role!")
                sys.exit(1)

            cursor.close()
            conn.close()

            print("")
            print("=" * 60)
            print("PostgreSQL PMM configuration completed successfully")
            print("=" * 60)

        except Exception as e:
            print(f"ERROR: Failed to configure PostgreSQL: {{e}}")
            import traceback
            traceback.print_exc()
            sys.exit(1)
    """
    ).strip()

    # Execute the configuration script via heredoc to avoid shell escaping issues
    LOG.info("Executing PostgreSQL configuration script...")
    config_cmd = dedent(
        f"""
        python3 <<'PYTHON_SCRIPT_EOF'
{python_script}
PYTHON_SCRIPT_EOF
    """
    ).strip()

    exit_code, stdout, stderr = instance.execute_command(
        config_cmd, execution_timeout=300
    )

    # Log the output
    if stdout:
        for line in stdout.strip().split("\n"):
            LOG.info("  %s", line)

    if exit_code != 0:
        LOG.error("=" * 80)
        LOG.error("POSTGRESQL PMM CONFIGURATION FAILED")
        LOG.error("=" * 80)
        if stderr:
            LOG.error("Error output:")
            for line in stderr.strip().split("\n"):
                LOG.error("  %s", line)
        raise RuntimeError(f"PostgreSQL configuration failed with exit code {exit_code}")

    LOG.info("=" * 80)
    LOG.info("PostgreSQL successfully configured for PMM monitoring")
    LOG.info("=" * 80)
