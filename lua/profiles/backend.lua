return {
    plugins = {
        session = require("plugins.session"),
        ["session-persistence-sqlite"] = require("plugins.session_persistence"),
        ["session-query"] = require("plugins.session_query"),
        ["history-application"] = require("plugins.history_application"),
        agent = require("plugins.agent"),
        subagent = require("plugins.subagent"),
        ["subagent-spawn-in-process"] = require("plugins.subagent_spawn_in_process"),
        ["tool-subagent"] = require("plugins.tool_subagent"),
        ["tool-subagent-control"] = require("plugins.tool_subagent_control"),
        llm = require("plugins.llm"),
        compaction = require("plugins.compaction"),
        tools = require("plugins.tools"),
        ["workspace-tools"] = require("plugins.workspace_tools"),
        ["permission-policy"] = require("plugins.permission_policy"),
        ["agent-loop"] = require("plugins.agent_loop"),
        application = require("plugins.application"),
    },
    bundles = { backend = require("bundles.backend") },
    profiles = {
        backend = { bundles = { "backend" } },
        history = { bundles = {}, overlay = {
            { op = "add", id = "session-query", plugin = "session-query" },
            { op = "add", id = "application", plugin = "history-application" },
        } },
    },
}
