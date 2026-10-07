from gemma_agent.tools import EXPECTED_TOOLS, installed_tools


def test_installed_swegemma_has_all_expected_tools():
    pkg = installed_tools()
    if not pkg:                          # swegemma not installed → nothing to check
        return
    assert set(EXPECTED_TOOLS) <= pkg
