from src.interfaces.middleware.auth_middleware import is_public_path


def test_public_paths_match_whole_segments():
    assert is_public_path("/api/v1/health")
    assert is_public_path("/api/v1/access-requests/123/approve")
    assert is_public_path("/docs/oauth2-redirect")
    assert not is_public_path("/api/v1/health-records")
    assert not is_public_path("/api/v1/scale/sync-anything")
