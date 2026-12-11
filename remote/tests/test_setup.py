def test_skills_extension_importable():
    # Fails if the SDK is not the pinned GitHub commit (PyPI 2.3.0 has no Skills).
    from mcp.client.extensions.skills import Skills as ClientSkills
    from mcp.server.skills import Skills

    assert isinstance(Skills, type) and isinstance(ClientSkills, type)
