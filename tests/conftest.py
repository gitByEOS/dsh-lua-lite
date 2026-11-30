"""旧实例内切片显式隔离存储根，持久契约用例自行传入共享home。"""

from itertools import count

import pytest


@pytest.fixture(autouse=True)
def isolate_default_project_home(tmp_path_factory, monkeypatch):
    from dsh_lua.host.project_store import ProjectStore

    initialize = ProjectStore.__init__
    sequence = count()
    storage_root = tmp_path_factory.mktemp("isolated-project-storage")

    def isolated(self, home, workspace):
        selected = home if home is not None else storage_root / f"instance-home-{next(sequence)}"
        initialize(self, selected, workspace)

    monkeypatch.setattr(ProjectStore, "__init__", isolated)
    monkeypatch.setenv("DSH_LUA_HOME", str(storage_root / "cli-home"))
