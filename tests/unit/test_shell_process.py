"""持久 Bash 的宿主原语，不依赖模型与 Job 注册表。"""

import asyncio
import os
import shlex

import pytest

from dsh_lua.api import ApplicationError
from dsh_lua.host.shell_process import ShellProcesses


FULL = "danger-full-access"


async def ignore_output(channel, text):
    pass


def run(coroutine):
    return asyncio.run(coroutine)


def test_real_shell_retains_directory_exports_and_nonzero(tmp_path):
    async def scenario():
        shells = ShellProcesses(tmp_path, FULL)
        nested = tmp_path / "nested"
        nested.mkdir()
        try:
            assert (await shells.prepare(FULL))["state"] == "available"
            result = await shells.execute("owner", "first", "cd nested; export SHARED_VALUE='已保留'; false", FULL, None, ignore_output)
            assert result["exit_code"] == 1
            result = await shells.execute("owner", "next", 'printf "%s\\n%s" "$PWD" "$SHARED_VALUE"', FULL, None, ignore_output)
            assert result["stdout"] == str(nested.resolve()) + "\n已保留"
            other = await shells.execute("other", "other", 'printf "%s" "${SHARED_VALUE-unset}"', FULL, None, ignore_output)
            assert other["stdout"] == "unset"
        finally:
            await shells.aclose()
    run(scenario())


def test_control_channel_is_not_stdout_marker_and_streams(tmp_path):
    async def scenario():
        shells = ShellProcesses(tmp_path, FULL)
        chunks = []
        async def append(channel, text):
            chunks.append((channel, text))
        try:
            result = await shells.execute("owner", "token", "printf '__DSH_DONE__:0\\n'; printf '错误' >&2; printf '尾巴'", FULL, 1000, append)
            assert result == {"exit_code": 0, "stdout": "__DSH_DONE__:0\n尾巴", "stderr": "错误", "is_truncated": False}
            assert "".join(text for channel, text in chunks if channel == "stdout") == result["stdout"]
            assert "".join(text for channel, text in chunks if channel == "stderr") == result["stderr"]
        finally:
            await shells.aclose()
    run(scenario())


def test_ac_jb_029(tmp_path):
    async def scenario():
        shells = ShellProcesses(tmp_path, FULL)
        started = asyncio.Event()
        async def append(channel, text):
            started.set()
        try:
            first = asyncio.create_task(shells.execute("owner", "first", "printf start; sleep 0.25; export RETAINED=yes; printf done", FULL, None, append))
            await asyncio.wait_for(started.wait(), 2)
            queued = asyncio.create_task(shells.execute("owner", "queued", "export RETAINED=wrong", FULL, None, ignore_output))
            await asyncio.sleep(0)
            await shells.cancel("queued")
            with pytest.raises(asyncio.CancelledError):
                await queued
            assert (await first)["stdout"] == "startdone"
            result = await shells.execute("owner", "next", 'printf "%s" "$RETAINED"', FULL, None, ignore_output)
            assert result["stdout"] == "yes"
        finally:
            await shells.aclose()
    run(scenario())


@pytest.mark.parametrize("stop", ["exit", "timeout", "cancel"])
def test_exit_timeout_and_cancel_reset_environment(tmp_path, stop):
    async def scenario():
        shells = ShellProcesses(tmp_path, FULL)
        started = asyncio.Event()
        async def append(channel, text):
            started.set()
        try:
            command = "export TRANSIENT=yes; cd /; printf started; " + ("exit 7" if stop == "exit" else "sleep 20")
            task = asyncio.create_task(shells.execute("owner", "active", command, FULL, 50 if stop == "timeout" else None, append))
            if stop == "cancel":
                await asyncio.wait_for(started.wait(), 2)
                await shells.cancel("active")
                with pytest.raises(asyncio.CancelledError):
                    await task
            elif stop == "timeout":
                with pytest.raises(ApplicationError, match="shell_timeout"):
                    await task
            else:
                assert (await task)["exit_code"] == 7
            clean = await shells.execute("owner", "clean", 'printf "%s\\n%s" "$PWD" "${TRANSIENT-unset}"', FULL, None, ignore_output)
            assert clean["stdout"] == str(tmp_path.resolve()) + "\nunset"
        finally:
            await shells.aclose()
    run(scenario())


def test_foreground_promote_detaches_shell_and_joins(tmp_path):
    async def scenario():
        shells = ShellProcesses(tmp_path, FULL)
        try:
            promoted = await shells.execute(
                "owner", "slow", "export TRANSIENT=yes; printf started; sleep 0.4",
                FULL, 80, ignore_output, promote=True)
            assert promoted["promoted"] is True
            clean = await shells.execute(
                "owner", "clean", 'printf "%s|%s" "$PWD" "${TRANSIENT-unset}"',
                FULL, None, ignore_output)
            assert clean["stdout"] == str(tmp_path.resolve()) + "|unset"
            settled = await asyncio.wait_for(shells.join("owner", "slow"), 3)
            assert settled["exit_code"] == 0
        finally:
            await shells.aclose()
    run(scenario())


def test_background_snapshot_timeout_releases_foreground_slot(tmp_path):
    async def scenario():
        shells = ShellProcesses(tmp_path, FULL)
        try:
            await shells.execute("owner", "trap", "trap 'if [[ \"$BASH_COMMAND\" == \"builtin pwd -P\" ]]; then sleep 30; fi' DEBUG", FULL, 1000, ignore_output)
            with pytest.raises(ApplicationError, match="shell_snapshot_failed"):
                await asyncio.wait_for(shells.execute("owner", "background", "printf never", FULL, 1000,
                                                      ignore_output, background=True), 4)
            result = await shells.execute("owner", "next", "printf available", FULL, 1000, ignore_output)
            assert result["stdout"] == "available"
        finally:
            await shells.aclose()
    run(scenario())


def test_snapshot_shell_exit_does_not_break_next_foreground(tmp_path):
    async def scenario():
        shells = ShellProcesses(tmp_path, FULL)
        try:
            await shells.execute("owner", "setup", "trap 'if [[ \"$BASH_COMMAND\" == \"builtin pwd -P\" ]]; then exit 17; fi' DEBUG", FULL, 1000, ignore_output)
            with pytest.raises(ApplicationError, match="shell_snapshot_failed"):
                await shells.execute("owner", "background", "printf never", FULL, 1000, ignore_output, background=True)
            result = await shells.execute("owner", "next", "printf available", FULL, 1000, ignore_output)
            assert result["stdout"] == "available"
        finally:
            await shells.aclose()
    run(scenario())


def test_fifo_timeout_starts_after_execution_slot(tmp_path):
    async def scenario():
        shells = ShellProcesses(tmp_path, FULL)
        try:
            first = asyncio.create_task(shells.execute("owner", "first", "sleep .15; export ORDER=A", FULL, None, ignore_output))
            await asyncio.sleep(0)
            second = asyncio.create_task(shells.execute("owner", "second", 'printf "%s" "$ORDER"; export ORDER=B', FULL, 100, ignore_output))
            third = asyncio.create_task(shells.execute("owner", "third", 'printf "%s" "$ORDER"', FULL, 100, ignore_output))
            assert (await second)["stdout"] == "A"
            assert (await third)["stdout"] == "B"
            await first
        finally:
            await shells.aclose()
    run(scenario())


def test_output_is_bounded_utf8_but_always_drained(tmp_path):
    async def scenario():
        shells = ShellProcesses(tmp_path, FULL)
        counts = {"stdout": 0, "stderr": 0}
        async def append(channel, text):
            counts[channel] += len(text.encode("utf-8"))
        try:
            command = "printf '中文%.0s' {1..100000}; printf '错误%.0s' {1..100000} >&2; printf '\\377'"
            result = await shells.execute("owner", "large", command, FULL, 5000, append)
            assert result["exit_code"] == 0
            assert result["is_truncated"] is True
            assert len((result["stdout"] + result["stderr"]).encode("utf-8")) <= 256 * 1024
            assert counts["stdout"] >= 600000
            assert counts["stderr"] == 600000
        finally:
            await shells.aclose()
    run(scenario())


def test_environment_startup_injection_is_removed(tmp_path, monkeypatch):
    script = tmp_path / "injected.sh"
    script.write_text("export INJECTED=yes\n")
    monkeypatch.setenv("BASH_ENV", str(script))
    monkeypatch.setenv("ENV", str(script))
    monkeypatch.setenv("BASH_FUNC_injected%%", "() { printf bad; }")
    async def scenario():
        shells = ShellProcesses(tmp_path, FULL)
        try:
            result = await shells.execute("owner", "safe", 'printf "%s" "${INJECTED-unset}"; type injected', FULL, 1000, ignore_output)
            assert result["stdout"] == "unset"
            assert result["exit_code"] != 0
        finally:
            await shells.aclose()
    run(scenario())


def test_dispose_and_close_cancel_active_and_queued(tmp_path):
    async def scenario():
        shells = ShellProcesses(tmp_path, FULL)
        started = asyncio.Event()
        async def append(channel, text):
            started.set()
        active = asyncio.create_task(shells.execute("owner", "active", "printf active; sleep 20", FULL, None, append))
        await asyncio.wait_for(started.wait(), 2)
        queued = asyncio.create_task(shells.execute("owner", "queued", "printf forbidden", FULL, None, ignore_output))
        await asyncio.sleep(0)
        await asyncio.wait_for(shells.dispose("owner"), 3)
        assert await asyncio.gather(active, queued, return_exceptions=True)
        assert active.cancelled() and queued.cancelled()
        await shells.aclose()
        await shells.aclose()
        with pytest.raises(ApplicationError, match="shell_closed"):
            await shells.execute("new", "new", ":", FULL, None, ignore_output)
    run(scenario())


def test_permission_ceiling_and_live_profile_are_immutable(tmp_path):
    async def scenario():
        limited = ShellProcesses(tmp_path, "read-only")
        try:
            with pytest.raises(ApplicationError, match="permission_denied"):
                await limited.prepare(FULL)
        finally:
            await limited.aclose()
        shells = ShellProcesses(tmp_path, FULL)
        try:
            await shells.execute("owner", "full", ":", FULL, None, ignore_output)
            with pytest.raises(ApplicationError, match="shell_permission_mismatch"):
                await shells.execute("owner", "restricted", ":", "read-only", None, ignore_output)
        finally:
            await shells.aclose()
    run(scenario())


def test_command_survives_shell_parser_state_and_closes_idle_children(tmp_path):
    async def scenario():
        shells = ShellProcesses(tmp_path, FULL)
        try:
            result = await shells.execute("owner", "parser", "export VALUE='带引号'; # 尾部注释", FULL, 1000, ignore_output)
            assert result["exit_code"] == 0
            result = await shells.execute("owner", "syntax", "printf '", FULL, 1000, ignore_output)
            assert result["exit_code"] != 0
            retained = await shells.execute("owner", "retained", 'printf "%s" "$VALUE"', FULL, 1000, ignore_output)
            assert retained["stdout"] == "带引号"
            child = await shells.execute("owner", "child", "true & printf '%s' $!", FULL, 1000, ignore_output)
            child_pid = int(child["stdout"])
            with pytest.raises(ProcessLookupError):
                os.kill(child_pid, 0)
            idle = await shells.execute("owner", "idle", "printf '%s' $$", FULL, 1000, ignore_output)
            await shells.aclose()
            with pytest.raises(ProcessLookupError):
                os.kill(int(idle["stdout"]), 0)
        finally:
            await shells.aclose()
    run(scenario())


def test_slow_append_is_bounded_without_pipe_deadlock(tmp_path):
    async def scenario():
        shells = ShellProcesses(tmp_path, FULL)
        output_bytes = 0
        async def append(channel, text):
            nonlocal output_bytes
            await asyncio.sleep(0.01)
            output_bytes += len(text.encode("utf-8"))
        try:
            result = await shells.execute("owner", "large", "printf '中文%.0s' {1..1000000}", FULL, 15000, append)
            assert result["exit_code"] == 0
            assert result["is_truncated"]
            assert output_bytes == 6000000
        finally:
            await shells.aclose()
    run(scenario())


def test_caller_cancellation_waits_for_exit_and_queued_successor(tmp_path):
    async def scenario():
        shells = ShellProcesses(tmp_path, FULL)
        started = asyncio.Event()
        async def append(channel, text):
            started.set()
        try:
            active = asyncio.create_task(shells.execute("owner", "active", "export DIRTY=yes; printf ready; sleep 20", FULL, None, append))
            await asyncio.wait_for(started.wait(), 2)
            successor = asyncio.create_task(shells.execute("owner", "successor", 'printf "%s" "${DIRTY-clean}"', FULL, 1000, ignore_output))
            active.cancel()
            await asyncio.sleep(0.01)
            active.cancel()
            with pytest.raises(asyncio.CancelledError):
                await active
            assert (await successor)["stdout"] == "clean"
        finally:
            await shells.aclose()
    run(scenario())


def test_append_failure_does_not_leave_command_or_pipe_alive(tmp_path):
    async def scenario():
        shells = ShellProcesses(tmp_path, FULL)
        async def append(channel, text):
            await asyncio.sleep(0.01)
            raise RuntimeError("输出接收失败")
        try:
            with pytest.raises(RuntimeError, match="输出接收失败"):
                await asyncio.wait_for(shells.execute("owner", "failure", "printf 'x%.0s' {1..1000000}; sleep 20", FULL, None, append), 3)
            result = await shells.execute("owner", "next", "printf clean", FULL, 1000, ignore_output)
            assert result["stdout"] == "clean"
        finally:
            await shells.aclose()
    run(scenario())


def test_ac_jb_033(tmp_path, monkeypatch):
    from dsh_lua.host import shell_process
    async def scenario():
        shells = ShellProcesses(tmp_path, FULL)
        reached_control, release_append = asyncio.Event(), asyncio.Event()
        received, descriptors = [], set()
        original_start = shell_process._Shell.start.__func__
        original_read = shell_process.os.read
        original_resume = shell_process._Shell._resume_output
        original_control = shell_process._Shell._control

        async def start(cls, profile):
            shell = await original_start(cls, profile)
            descriptors.update(pipe.descriptor for pipe in shell.pipes[:2])
            return shell

        def read(descriptor, size):
            return original_read(descriptor, min(size, 1) if descriptor in descriptors else size)

        def resume(shell):
            if shell.completion is not None and shell.completion.done():
                asyncio.get_running_loop().call_later(0.1, original_resume, shell)
            else:
                original_resume(shell)

        def control(shell, data):
            original_control(shell, data)
            if shell.completion is not None and shell.completion.done():
                assert shell.capture.queue.full()
                assert all(pipe.is_paused for pipe in shell.pipes[:2])
                reached_control.set()

        async def append(channel, text):
            await release_append.wait()
            received.append((channel, text))

        monkeypatch.setattr(shell_process._Shell, "start", classmethod(start))
        monkeypatch.setattr(shell_process.os, "read", read)
        monkeypatch.setattr(shell_process._Shell, "_resume_output", resume)
        monkeypatch.setattr(shell_process._Shell, "_control", control)
        try:
            expected = "P" * 32 + "TAIL"
            active = asyncio.create_task(shells.execute("owner", "tail", f"printf '{expected}'", FULL, 2000, append))
            await asyncio.wait_for(reached_control.wait(), 2)
            release_append.set()
            result = await active
            assert result["stdout"] == expected
            assert "".join(text for channel, text in received if channel == "stdout") == expected
            monkeypatch.setattr(shell_process._Shell, "_control", original_control)
            following = await shells.execute("owner", "next", "printf next", FULL, 1000, ignore_output)
            assert following["stdout"] == "next"
        finally:
            await shells.aclose()
    run(scenario())


def test_control_pipe_flood_is_bounded(tmp_path):
    from dsh_lua.host.shell_process import _Shell
    shell = object.__new__(_Shell)
    shell.control = bytearray()
    shell.completion = None
    for _ in range(100):
        shell._control(b"x" * 16384)
    assert len(shell.control) <= 256


def test_unreleased_process_group_reports_cleanup_failure(tmp_path, monkeypatch):
    from dsh_lua.host import sandbox
    async def scenario():
        shells = ShellProcesses(tmp_path, FULL)
        await shells.execute("owner", "idle", ":", FULL, 1000, ignore_output)
        original = sandbox.os.killpg
        def keep_group_visible(pid, sig):
            if sig == 0:
                return
            original(pid, sig)
        with monkeypatch.context() as patch:
            patch.setattr(sandbox.os, "killpg", keep_group_visible)
            patch.setattr(sandbox, "CLOSE_TIMEOUT", 0.1)
            with pytest.raises(ApplicationError, match="shell_cleanup_failed"):
                await shells.aclose()
        with pytest.raises(ApplicationError, match="shell_cleanup_failed"):
            await shells.aclose()
    run(scenario())


def test_ac_jb_034(tmp_path):
    async def scenario():
        shells = ShellProcesses(tmp_path, FULL)
        gate = tmp_path / "writer-gate"
        os.mkfifo(gate)
        descriptor = os.open(gate, os.O_RDWR | os.O_NONBLOCK)
        entered = asyncio.Event()
        first_output = []

        async def append(channel, text):
            first_output.append(text)
            if "A-EARLY" in "".join(first_output):
                entered.set()

        try:
            command = f"(read -r value < {shlex.quote(str(gate))}; printf A-LATE) & printf A-EARLY"
            first = asyncio.create_task(shells.execute("owner", "first-writer", command, FULL, None, append))
            await asyncio.wait_for(entered.wait(), 2)
            assert not first.done(), "普通后台writer仍活时不能切换当前输出归属"
            following = asyncio.create_task(shells.execute("owner", "following", "printf B-OWN", FULL, 1000, ignore_output))
            os.write(descriptor, b"continue\n")
            assert (await first)["stdout"] == "A-EARLYA-LATE"
            assert (await following)["stdout"] == "B-OWN"
        finally:
            os.close(descriptor)
            await shells.aclose()
    run(scenario())


def test_close_terminates_same_process_group_child(tmp_path):
    async def scenario():
        shells = ShellProcesses(tmp_path, FULL)
        started = asyncio.Event()
        child_pid = None
        async def append(channel, text):
            nonlocal child_pid
            child_pid = int(text.strip())
            started.set()
        active = asyncio.create_task(shells.execute("owner", "active", "sleep 20 & printf '%s\\n' $!; wait", FULL, None, append))
        await asyncio.wait_for(started.wait(), 2)
        await asyncio.wait_for(shells.aclose(), 3)
        with pytest.raises(asyncio.CancelledError):
            await active
        with pytest.raises(ProcessLookupError):
            os.kill(child_pid, 0)
    run(scenario())
