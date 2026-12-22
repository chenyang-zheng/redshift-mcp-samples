"""Settings, read from environment variables only.

An MCP host starts this server as a child process and passes configuration in
the `env` block of its server entry, so there is no config file to keep in
sync and nothing account-specific lives in the repository.

    REDSHIFT_MCP_WORKGROUP    Redshift Serverless workgroup name       (one of
    REDSHIFT_MCP_CLUSTER_ID   provisioned cluster identifier            these two)
    REDSHIFT_MCP_DATABASE     database name                            (required)
    REDSHIFT_MCP_DB_USER      database user for temporary credentials  (cluster only, optional)
    REDSHIFT_MCP_SECRET_ARN   Secrets Manager secret with user/password (optional)
    REDSHIFT_MCP_ROLE_ARN     IAM role to assume before every call      (optional, recommended)
    REDSHIFT_MCP_REGION       AWS region    (optional, else the AWS SDK default chain)
    REDSHIFT_MCP_PROFILE      AWS profile   (optional, else the AWS SDK default chain)
    REDSHIFT_MCP_MAX_ROWS     most rows one statement may hand out over all pages, default 1000;
                              a tool can ask for less, not for more
    REDSHIFT_MCP_TIMEOUT      seconds before a statement is cancelled, default 300
    REDSHIFT_MCP_ALLOW_SUPERUSER   set to 1 to serve even when the database
                                   user is a superuser (not recommended)
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping

import boto3
from botocore.credentials import AssumeRoleCredentialFetcher, DeferredRefreshableCredentials
from botocore.session import get_session

from ..core.errors import SetupRequired

PREFIX = "REDSHIFT_MCP_"
ROLE_SESSION_NAME = "redshift-mcp"


class ConfigError(SetupRequired):
    """Something the operator has to fix in the setup (not a query failure)."""


@dataclass(frozen=True)
class Settings:
    workgroup: str | None = None
    cluster_id: str | None = None
    database: str | None = None
    db_user: str | None = None
    secret_arn: str | None = None
    role_arn: str | None = None
    region: str | None = None
    profile: str | None = None
    max_rows: int = 1000
    timeout_s: int = 300
    allow_superuser: bool = False

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        env = os.environ if env is None else env

        def get(name: str) -> str | None:
            return (env.get(PREFIX + name) or "").strip() or None

        def number(name: str, default: int) -> int:
            raw = get(name)
            if raw is None:
                return default
            try:
                value = int(raw)
            except ValueError:
                raise ConfigError(f"{PREFIX}{name} must be a whole number, got {raw!r}") from None
            if value < 1:
                raise ConfigError(f"{PREFIX}{name} must be at least 1, got {value}")
            return value

        settings = cls(
            workgroup=get("WORKGROUP"),
            cluster_id=get("CLUSTER_ID"),
            database=get("DATABASE"),
            db_user=get("DB_USER"),
            secret_arn=get("SECRET_ARN"),
            role_arn=get("ROLE_ARN"),
            region=get("REGION"),
            profile=get("PROFILE"),
            max_rows=number("MAX_ROWS", 1000),
            timeout_s=number("TIMEOUT", 300),
            allow_superuser=(get("ALLOW_SUPERUSER") or "").lower() in ("1", "true", "yes"),
        )
        settings.validate()
        return settings

    def validate(self) -> None:
        if bool(self.workgroup) == bool(self.cluster_id):
            raise ConfigError(
                f"Set exactly one of {PREFIX}WORKGROUP (Redshift Serverless) "
                f"or {PREFIX}CLUSTER_ID (provisioned cluster)."
            )
        if not self.database:
            raise ConfigError(f"Set {PREFIX}DATABASE to the database to read from.")
        if self.db_user and not self.cluster_id:
            raise ConfigError(f"{PREFIX}DB_USER only applies to a provisioned cluster ({PREFIX}CLUSTER_ID).")
        if self.db_user and self.secret_arn:
            raise ConfigError(f"Set {PREFIX}DB_USER or {PREFIX}SECRET_ARN, not both.")

    def target(self) -> dict:
        """The connection arguments every statement is submitted with.

        How the Data API signs in to the database follows from which of
        these are present:

          workgroup                    as the caller's IAM identity (IAM:<user> / IAMR:<role>)
          cluster                      as the caller's IAM identity
          cluster + db_user            as that database user, with temporary credentials
          workgroup|cluster + secret   as the user stored in the secret
        """
        target: dict = {"Database": self.database}
        if self.workgroup:
            target["WorkgroupName"] = self.workgroup
        else:
            target["ClusterIdentifier"] = self.cluster_id
        if self.secret_arn:
            target["SecretArn"] = self.secret_arn
        elif self.db_user:
            target["DbUser"] = self.db_user
        return target

    def session(self) -> boto3.Session:
        """The AWS session queries run under.

        With REDSHIFT_MCP_ROLE_ARN set, the role is assumed on first use and
        re-assumed before it expires, so a long-lived server keeps working.
        Credentials stay in memory; nothing is written to disk.

        The role session name is fixed on purpose: the Data API only lets the
        identity that submitted a statement describe it and read its result.
        """
        base = boto3.Session(profile_name=self.profile, region_name=self.region)
        if not self.role_arn:
            return base
        source = base.get_credentials()
        if source is None:
            raise ConfigError(
                "No AWS credentials found to assume the role with. Configure the AWS SDK "
                f"default credential chain or set {PREFIX}PROFILE."
            )
        fetcher = AssumeRoleCredentialFetcher(
            client_creator=base._session.create_client,
            source_credentials=source,
            role_arn=self.role_arn,
            extra_args={"RoleSessionName": ROLE_SESSION_NAME, "DurationSeconds": 3600},
        )
        botocore_session = get_session()
        botocore_session._credentials = DeferredRefreshableCredentials(
            method="assume-role", refresh_using=fetcher.fetch_credentials
        )
        return boto3.Session(botocore_session=botocore_session, region_name=base.region_name)
