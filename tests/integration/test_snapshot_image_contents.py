"""FR-38, AC-38, T-38, C06: the built snapshot image holds no CV tables, migrations, models or
config. Skipped until the image build lands (PLAN-001 T78)."""

import pytest

pytestmark = pytest.mark.docker


@pytest.mark.skip(reason="waits for the image build, PLAN-001 T78")
def test_built_image_has_no_cv_artefacts() -> None:
    """Placeholder for the image half of C06: list the image's files and assert that
    `migrations_cv`, `cv_tables`, `cv_store`, model directories and CV settings are absent."""
    raise AssertionError("not implemented")
