import re

import cartwright


def test_version_is_semver():
    assert re.fullmatch(r"\d+\.\d+\.\d+", cartwright.__version__)
