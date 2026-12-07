from __future__ import annotations


async def test_unknown_paths_are_404_not_401(client):
    resp = await client.get("/api/v1/does-not-exist")
    assert resp.status_code == 404
    assert resp.json()["code"] == "not_found"
    # Known paths still ask for authentication, whatever the method.
    assert (await client.get("/api/v1/animals/")).status_code == 401
    assert (await client.patch("/api/v1/animals/")).status_code == 401
    assert (await client.get("/api/v1/dashboard/today")).status_code == 401


async def test_path_without_trailing_slash_still_redirects(
    client, seeded_memberships, tenant_id, token_factory
):
    headers = {
        "Authorization": f"Bearer {token_factory(seeded_memberships['admin'])}",
        "X-Tenant-ID": str(tenant_id),
    }
    # /animals is only routed as /animals/: FastAPI's 307, not our 404.
    resp = await client.get("/api/v1/animals", headers=headers, follow_redirects=False)
    assert resp.status_code == 307
    assert resp.headers["location"].endswith("/api/v1/animals/")
    # And it still needs authentication like the real path.
    assert (await client.get("/api/v1/animals")).status_code == 401
    # The other way round too: /dashboard/today/ -> /dashboard/today.
    resp = await client.get("/api/v1/dashboard/today/", headers=headers, follow_redirects=False)
    assert resp.status_code == 307
    assert (await client.get("/api/v1/nope/", headers=headers)).status_code == 404
