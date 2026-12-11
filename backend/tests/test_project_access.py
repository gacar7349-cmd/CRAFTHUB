from backend.app.projects.access import is_project_admin, is_project_writer
from backend.app.projects.models import ProjectRole


def test_project_access_roles_are_centralized() -> None:
    assert is_project_admin(ProjectRole.OWNER)
    assert is_project_admin(ProjectRole.ADMIN)
    assert is_project_writer(ProjectRole.DEVELOPER)
    assert not is_project_writer(ProjectRole.VIEWER)
