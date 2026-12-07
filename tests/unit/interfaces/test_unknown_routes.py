from __future__ import annotations


async def test_unknown_paths_are_404_not_401(client):
    resp = await client.get("/api/v1/does-not-exist")
    assert resp.status_code == 404
    assert resp.json()["code"] == "not_found"
    # Known paths still ask for authentication, whatever the method.
    assert (await client.get("/api/v1/animals/")).status_code == 401
    assert (await client.patch("/api/v1/animals/")).status_code == 401
    assert (await client.get("/api/v1/dashboard/today")).status_code == 401
