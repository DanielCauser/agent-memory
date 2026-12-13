from agent_memory.secret_scan import scan


def test_scan_githubPat_detected():
    assert "github-pat" in scan("token ghp_" + "a1B2" * 9)


def test_scan_gitlabPat_detected():
    assert "gitlab-pat" in scan("glpat-" + "x" * 20)


def test_scan_bearer_detected():
    assert "bearer" in scan("Authorization: Bearer abcdef1234567890XYZ")


def test_scan_pragmaKey_detected():
    assert "pragma-key" in scan("PRAGMA key = 'hunter2hunter2'")


def test_scan_denylistLiteral_detected():
    assert "denylist" in scan("my secret-literal-xyz here", denylist=["secret-literal-xyz"])


def test_scan_placeholderKey_clean():
    assert scan("PRAGMA key = '<key>'") == []


def test_scan_pathToSecretOnly_clean():
    assert scan("the Password const in StorageBase.cs") == []
