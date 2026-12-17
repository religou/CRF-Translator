"""测试共用的数据准备函数。"""

from sqlalchemy import select

from backend.models import Project, utcnow

DEFAULT_PROJECT_CODE = "SHR-TEST-001"


def ensure_project(session, code: str = DEFAULT_PROJECT_CODE) -> int:
    """返回方案编号为 code 的项目 id，不存在时新建。"""
    project = session.scalar(select(Project).where(Project.code_key == code.lower()))
    if project is None:
        now = utcnow()
        project = Project(code=code, code_key=code.lower(), name=None, created_at=now, updated_at=now)
        session.add(project)
        session.commit()
    return project.id
