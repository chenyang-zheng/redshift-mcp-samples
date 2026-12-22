import pytest

from redshift_mcp_skeleton.redshift.config import ConfigError, Settings


def env(**kw):
    return {f"REDSHIFT_MCP_{k}": v for k, v in kw.items()}


def test_serverless_signs_in_as_the_iam_identity():
    s = Settings.from_env(env(WORKGROUP="wg", DATABASE="db"))
    assert s.target() == {"WorkgroupName": "wg", "Database": "db"}


def test_cluster_signs_in_as_the_iam_identity():
    s = Settings.from_env(env(CLUSTER_ID="cl", DATABASE="db"))
    assert s.target() == {"ClusterIdentifier": "cl", "Database": "db"}


def test_cluster_with_database_user():
    s = Settings.from_env(env(CLUSTER_ID="cl", DATABASE="db", DB_USER="reader"))
    assert s.target() == {"ClusterIdentifier": "cl", "Database": "db", "DbUser": "reader"}


@pytest.mark.parametrize("where", [{"WORKGROUP": "wg"}, {"CLUSTER_ID": "cl"}])
def test_secret_works_with_either_kind(where):
    s = Settings.from_env(env(DATABASE="db", SECRET_ARN="arn:secret", **where))
    assert s.target()["SecretArn"] == "arn:secret" and "DbUser" not in s.target()


@pytest.mark.parametrize(
    "bad",
    [
        {},                                                               # nothing configured
        {"DATABASE": "db"},                                               # no workgroup or cluster
        {"WORKGROUP": "wg", "CLUSTER_ID": "cl", "DATABASE": "db"},        # both
        {"WORKGROUP": "wg"},                                              # no database
        {"WORKGROUP": "wg", "DATABASE": "db", "DB_USER": "reader"},       # DbUser is cluster-only
        {"CLUSTER_ID": "cl", "DATABASE": "db", "DB_USER": "u", "SECRET_ARN": "arn:secret"},
        {"WORKGROUP": "wg", "DATABASE": "db", "MAX_ROWS": "many"},
        {"WORKGROUP": "wg", "DATABASE": "db", "TIMEOUT": "0"},
    ],
)
def test_invalid_configuration_is_rejected(bad):
    with pytest.raises(ConfigError):
        Settings.from_env(env(**bad))


def test_defaults_and_overrides():
    s = Settings.from_env(env(WORKGROUP=" wg ", DATABASE="db"))
    assert (s.workgroup, s.max_rows, s.timeout_s, s.allow_superuser) == ("wg", 1000, 300, False)
    assert (s.region, s.profile, s.role_arn) == (None, None, None)  # left to the AWS SDK default chain
    s = Settings.from_env(env(WORKGROUP="wg", DATABASE="db", MAX_ROWS="50", TIMEOUT="10", ALLOW_SUPERUSER="1"))
    assert (s.max_rows, s.timeout_s, s.allow_superuser) == (50, 10, True)


def test_other_environment_variables_are_ignored():
    s = Settings.from_env({"REDSHIFT_MCP_WORKGROUP": "wg", "REDSHIFT_MCP_DATABASE": "db", "WORKGROUP": "other"})
    assert s.workgroup == "wg"
