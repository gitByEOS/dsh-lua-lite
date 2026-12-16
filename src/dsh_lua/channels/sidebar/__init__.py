"""可挂载对话侧栏。只提供事件投影和静态资源。"""

from dsh_lua.channels.sidebar.project import project_event, project_session_events, render_sidebar_assets

from dsh_lua.channels.sidebar.schema import SidebarEvent, SidebarSnapshot

__all__ = ["project_event", "project_session_events", "render_sidebar_assets", "SidebarEvent", "SidebarSnapshot"]
