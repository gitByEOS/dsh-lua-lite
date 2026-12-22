"""每所有者前台持久Bash与后台独立执行体，不保存Job业务状态。"""

import asyncio
import codecs
from dataclasses import dataclass, field
import os
import shlex

from dsh_lua.api import ApplicationError
from dsh_lua.host.sandbox import CLOSE_TIMEOUT, Sandbox, clean_environment, finish_cleanup, stop_process_group


OUTPUT_LIMIT = 256 * 1024
SNAPSHOT_TIMEOUT = 1


class _Capture:
    def __init__(self, append, resume):
        self.append = append
        self.resume = resume
        self.decoders = {channel: codecs.getincrementaldecoder("utf-8")("replace")
                         for channel in ("stdout", "stderr")}
        self.parts = {"stdout": [], "stderr": []}
        self.remaining = OUTPUT_LIMIT
        self.is_truncated = False
        self.queue = asyncio.Queue(maxsize=16)
        self.pump = asyncio.create_task(self._pump())

    def feed(self, channel, data):
        text = self.decoders[channel].decode(data)
        self._store(channel, text)

    def _store(self, channel, text):
        if not text:
            return
        encoded = text.encode("utf-8")
        kept = encoded[:self.remaining].decode("utf-8", "ignore")
        if kept:
            self.parts[channel].append(kept)
        kept_bytes = len(kept.encode("utf-8"))
        self.remaining -= kept_bytes
        self.is_truncated |= len(encoded) > kept_bytes
        self.queue.put_nowait((channel, text))

    async def _pump(self):
        while True:
            item = await self.queue.get()
            if item is None:
                return
            self.resume()
            try:
                await self.append(*item)
            finally:
                self.queue.task_done()

    async def _join(self):
        joining = asyncio.create_task(self.queue.join())
        try:
            done, _ = await asyncio.wait({joining, self.pump}, return_when=asyncio.FIRST_COMPLETED)
            if self.pump in done:
                self.pump.result()
            await joining
        finally:
            joining.cancel()
            await asyncio.gather(joining, return_exceptions=True)

    async def finish(self, code):
        await self._join()
        for channel, decoder in self.decoders.items():
            self._store(channel, decoder.decode(b"", final=True))
        if self.pump.done():
            self.pump.result()
        enqueuing = asyncio.create_task(self.queue.put(None))
        try:
            done, _ = await asyncio.wait({enqueuing, self.pump}, return_when=asyncio.FIRST_COMPLETED)
            if self.pump in done:
                self.pump.result()
            await enqueuing
            await self.pump
        finally:
            enqueuing.cancel()
            await asyncio.gather(enqueuing, return_exceptions=True)
        return {"exit_code": code, "stdout": "".join(self.parts["stdout"]),
                "stderr": "".join(self.parts["stderr"]), "is_truncated": self.is_truncated}

    async def aclose(self):
        self.pump.cancel()
        await asyncio.gather(self.pump, return_exceptions=True)


class _Pipe:
    def __init__(self, descriptor, consume, can_read=lambda: True):
        self.descriptor = descriptor
        self.consume = consume
        self.can_read = can_read
        self.is_paused = True
        os.set_blocking(descriptor, False)
        self.resume()

    def resume(self):
        if self.descriptor is not None and self.is_paused:
            asyncio.get_running_loop().add_reader(self.descriptor, self.drain)
            self.is_paused = False

    def pause(self):
        if self.descriptor is not None and not self.is_paused:
            asyncio.get_running_loop().remove_reader(self.descriptor)
            self.is_paused = True

    def drain(self):
        if self.descriptor is None:
            return True
        for _ in range(16):
            if not self.can_read():
                self.pause()
                return False
            try:
                data = os.read(self.descriptor, 16384)
            except BlockingIOError:
                return True
            if not data:
                self.close()
                return True
            self.consume(data)
        return False

    def close(self):
        if self.descriptor is not None:
            self.pause()
            os.close(self.descriptor)
            self.descriptor = None


class _Shell:
    def __init__(self, profile, process, descriptors, control_descriptor):
        self.profile = profile
        self.process = process
        self.control_descriptor = control_descriptor
        self.capture = None
        self.completion = None
        self.token = None
        self.control = bytearray()
        self.pipes = [_Pipe(descriptors[0], lambda data: self._output("stdout", data), self._can_read),
                      _Pipe(descriptors[1], lambda data: self._output("stderr", data), self._can_read),
                      _Pipe(descriptors[2], self._control)]
        self.waiter = asyncio.create_task(self._wait())
        self.closing = None

    @classmethod
    async def start(cls, profile, *, environment=None):
        pipes = [os.pipe() for _ in range(3)]
        control_descriptor = pipes[2][1]
        spawning = asyncio.create_task(asyncio.create_subprocess_exec(
            *profile.arguments, cwd=profile.root, env=clean_environment() if environment is None else environment,
            stdin=asyncio.subprocess.PIPE, stdout=pipes[0][1], stderr=pipes[1][1],
            pass_fds=(control_descriptor,), close_fds=True, start_new_session=True))
        try:
            process = await asyncio.shield(spawning)
            return cls(profile, process, [pipe[0] for pipe in pipes], control_descriptor)
        except BaseException:
            try:
                process = await finish_cleanup(spawning)
                await finish_cleanup(asyncio.create_task(stop_process_group(process)))
            finally:
                for descriptor, _ in pipes:
                    os.close(descriptor)
            raise
        finally:
            for _, descriptor in pipes:
                os.close(descriptor)

    def _can_read(self):
        return self.capture is None or not self.capture.queue.full()

    def _resume_output(self):
        for pipe in self.pipes[:2]:
            pipe.resume()

    def _output(self, channel, data):
        if self.capture is not None:
            self.capture.feed(channel, data)

    def _drain_output(self):
        return [pipe.drain() for pipe in self.pipes[:2]]

    async def _flush_output(self):
        # 控制已到，仍须显式排空背压暂停的管道，不能依赖就绪回调顺序。
        await self.capture._join()
        while True:
            is_drained = all(self._drain_output())
            await self.capture._join()
            if is_drained:
                return

    def _control(self, data):
        if len(self.control) + len(data) > 256:
            self.control.clear()
            self._protocol_failed()
            return
        self.control.extend(data)
        if b"\n" not in self.control:
            return
        line, _, remaining = self.control.partition(b"\n")
        self.control[:] = remaining
        try:
            token, code = line.decode("ascii").split(":")
            code = int(code)
            if token != self.token or not 0 <= code <= 255 or remaining:
                raise ValueError("控制管道状态不匹配")
        except (ValueError, UnicodeError):
            self._protocol_failed()
            return
        self._drain_output()
        if self.completion is not None and not self.completion.done():
            self.completion.set_result(code)

    def _protocol_failed(self):
        if self.completion is not None and not self.completion.done():
            self.completion.set_exception(ApplicationError("shell_protocol_failed"))

    async def _wait(self):
        code = await self.process.wait()
        self._drain_output()
        if self.completion is not None and not self.completion.done():
            self.completion.set_result(code)

    def _snapshot(self):
        return {"promoted": True, "stdout": "".join(self.capture.parts["stdout"]),
                "stderr": "".join(self.capture.parts["stderr"]), "is_truncated": self.capture.is_truncated}

    async def execute(self, token, command, append, timeout_s=None, promote=False):
        self.capture = _Capture(append, self._resume_output)
        self.completion = asyncio.get_running_loop().create_future()
        self.token = token
        parked = False
        # eval 在当前 Bash 执行；用户 stdin 不得消费宿主随后送入的控制语句。
        script = (f"builtin eval -- {shlex.quote(command)} </dev/null\n"
                  "__dsh_exit_code=$?\n"
                  "builtin wait\n"
                  f"builtin printf '%s:%d\\n' {shlex.quote(token)} \"$__dsh_exit_code\" >&{self.control_descriptor}\n")
        try:
            self.process.stdin.write(script.encode("utf-8"))
            await self.process.stdin.drain()
            if self.process.returncode is not None and not self.completion.done():
                self.completion.set_result(self.process.returncode)
            done, _ = await asyncio.wait({self.completion, self.capture.pump}, timeout=timeout_s,
                                         return_when=asyncio.FIRST_COMPLETED)
            if not done:
                if not promote:
                    raise ApplicationError("shell_timeout")
                parked = True
                return self._snapshot()
            if self.capture.pump in done and not self.completion.done():
                self.capture.pump.result()
                raise ApplicationError("shell_output_failed")
            code = self.completion.result()
            await self._flush_output()
            return await self.capture.finish(code)
        finally:
            if not parked:
                await self.capture.aclose()
                self.capture = None
                self.completion = None
                self.token = None

    async def _close(self):
        try:
            await stop_process_group(self.process)
            await self.waiter
        finally:
            self._drain_output()
            for pipe in self.pipes:
                pipe.close()
            self.process.stdin.close()
            try:
                async with asyncio.timeout(CLOSE_TIMEOUT):
                    await self.process.stdin.wait_closed()
            except (BrokenPipeError, ConnectionResetError):
                pass

    async def aclose(self):
        if self.capture is not None:
            capture, self.capture = self.capture, None
            await capture.aclose()
        if self.closing is None:
            self.closing = asyncio.create_task(self._close())
        await finish_cleanup(self.closing)


@dataclass(slots=True)
class _Owner:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    shell: _Shell | None = None
    state: str = "open"
    closing: asyncio.Task | None = None


class ShellProcesses:
    def __init__(self, workspace, permission_mode, extra_writable_dirs=()):
        self.sandbox = Sandbox(workspace, permission_mode, extra_writable_dirs)
        self.owners = {}
        self.requests = {}
        self.parked = {}
        self.closing = None

    async def prepare(self, mode):
        if self.closing is not None:
            raise ApplicationError("shell_closed")
        profile = await self.sandbox.prepare(mode)
        return {"state": "available", "backend": profile.backend}

    def _validate(self, owner, token, command, timeout_ms, append):
        if (type(owner) is not str or not owner or type(token) is not str or not token
                or len(token) > 128 or ":" in token or "\n" in token or not token.isascii()
                or type(command) is not str or not command.strip() or "\x00" in command
                or (timeout_ms is not None and (type(timeout_ms) is not int or not 1 <= timeout_ms <= 86400000))
                or not callable(append)):
            raise ApplicationError("invalid_shell_arguments")
        try:
            command.encode("utf-8")
        except UnicodeError as error:
            raise ApplicationError("invalid_shell_arguments") from error
        if token in self.requests:
            raise ApplicationError("shell_token_in_use")
        if self.closing is not None:
            raise ApplicationError("shell_closed")

    async def _reset(self, owner):
        if owner.shell is not None:
            shell = owner.shell
            try:
                await shell.aclose()
            except BaseException:
                owner.state = "closed"
                raise
            owner.shell = None

    async def _execute(self, owner_name, owner, token, command, mode, timeout_ms, append, promote):
        async with owner.lock:
            if owner.state != "open":
                raise ApplicationError("shell_closed")
            profile = await self.sandbox.prepare(mode)
            if owner.shell is not None and owner.shell.profile != profile:
                raise ApplicationError("shell_permission_mismatch")
            try:
                if owner.shell is None:
                    owner.shell = await _Shell.start(profile)
                result = await owner.shell.execute(
                    token, command, append, None if timeout_ms is None else timeout_ms / 1000, promote)
                if result.get("promoted"):
                    self.parked[token] = (owner_name, owner.shell)
                    owner.shell = None
                    return result
                if owner.shell.process.returncode is not None:
                    await self._reset(owner)
                return result
            except BaseException:
                await self._reset(owner)
                raise

    async def _capture_snapshot(self, owner, token, append):
        try:
            async with asyncio.timeout(SNAPSHOT_TIMEOUT):
                return await owner.shell.execute(token, "builtin pwd -P; builtin printf '\\0'; builtin export -p", append)
        except BaseException:
            await self._reset(owner)
            raise

    async def _background_snapshot(self, owner, token, mode):
        async def ignore(channel, text):
            pass
        async with owner.lock:
            if owner.state != "open":
                raise ApplicationError("shell_closed")
            profile = await self.sandbox.prepare(mode)
            if owner.shell is not None and owner.shell.profile != profile:
                raise ApplicationError("shell_permission_mismatch")
            if owner.shell is None:
                owner.shell = await _Shell.start(profile)
            snapshot = asyncio.create_task(self._capture_snapshot(owner, token, ignore))
            try:
                result = await asyncio.shield(snapshot)
            except asyncio.CancelledError:
                try:
                    await finish_cleanup(snapshot)
                except TimeoutError:
                    pass
                raise
            except TimeoutError as error:
                raise ApplicationError("shell_snapshot_failed") from error
            if owner.shell.process.returncode is not None:
                await self._reset(owner)
            directory, separator, exports = result["stdout"].partition("\0")
            if result["exit_code"] or result["is_truncated"] or not separator or not directory.endswith("\n"):
                raise ApplicationError("shell_snapshot_failed")
            return profile, directory[:-1], exports

    async def _execute_background(self, owner, token, command, mode, timeout_ms, append):
        profile, directory, exports = await self._background_snapshot(owner, token, mode)
        shell = None
        try:
            async with asyncio.timeout(None if timeout_ms is None else timeout_ms / 1000):
                shell = await _Shell.start(profile, environment={})
                script = exports + "\nbuiltin cd -- " + shlex.quote(directory) + " && builtin eval -- " + shlex.quote(command)
                return await shell.execute(token, script, append)
        except TimeoutError as error:
            raise ApplicationError("shell_timeout") from error
        finally:
            if shell is not None:
                await finish_cleanup(asyncio.create_task(shell.aclose()))

    async def execute(self, owner, token, command, mode, timeout_ms, append, *, background=False, promote=False):
        self._validate(owner, token, command, timeout_ms, append)
        if type(background) is not bool or type(promote) is not bool:
            raise ApplicationError("invalid_shell_arguments")
        slot = self.owners.setdefault(owner, _Owner())
        self.requests[token] = (owner, asyncio.current_task())
        try:
            if background:
                return await self._execute_background(slot, token, command, mode, timeout_ms, append)
            return await self._execute(owner, slot, token, command, mode, timeout_ms, append, promote)
        except OSError as error:
            raise ApplicationError("shell_unavailable") from error
        finally:
            self.requests.pop(token, None)

    async def join(self, owner, token):
        record = self.parked.get(token)
        if record is None or record[0] != owner:
            raise ApplicationError("shell_not_running")
        shell = record[1]
        code = await shell.completion
        try:
            if shell.capture is not None:
                await shell._flush_output()
                result = await shell.capture.finish(code)
                shell.capture = None
            else:
                result = {"exit_code": code, "stdout": "", "stderr": "", "is_truncated": False}
        finally:
            self.parked.pop(token, None)
            await shell.aclose()
        return result

    async def _close_parked(self, tokens):
        for token in tokens:
            record = self.parked.pop(token, None)
            if record is not None:
                await record[1].aclose()

    async def cancel(self, token):
        if token in self.parked:
            await self._close_parked((token,))
            return
        request = self.requests.get(token)
        if request is None:
            return
        task = request[1]
        task.cancel()
        done, _ = await asyncio.wait({task}, timeout=CLOSE_TIMEOUT)
        if not done:
            raise ApplicationError("shell_cleanup_failed")
        if not task.cancelled() and task.exception() is not None:
            raise task.exception()

    async def _dispose(self, owner, slot):
        tasks = {task for request_owner, task in tuple(self.requests.values()) if request_owner == owner}
        for task in tasks:
            task.cancel()
        if tasks:
            done, pending = await asyncio.wait(tasks, timeout=CLOSE_TIMEOUT)
            if pending:
                raise ApplicationError("shell_cleanup_failed")
            for task in done:
                if not task.cancelled() and task.exception() is not None:
                    raise ApplicationError("shell_cleanup_failed") from task.exception()
        await self._close_parked(tuple(token for token, record in self.parked.items() if record[0] == owner))
        await self._reset(slot)
        slot.state = "closed"

    async def dispose(self, owner):
        slot = self.owners.setdefault(owner, _Owner())
        if slot.closing is None:
            slot.state = "closing"
            slot.closing = asyncio.create_task(self._dispose(owner, slot))
        await asyncio.shield(slot.closing)

    async def _close(self):
        tasks = [asyncio.create_task(self.dispose(owner)) for owner in tuple(self.owners)]
        if not tasks:
            return
        done, pending = await asyncio.wait(tasks, timeout=CLOSE_TIMEOUT)
        if pending:
            for task in pending:
                task.cancel()
            raise ApplicationError("shell_cleanup_failed")
        errors = [task.exception() for task in done if not task.cancelled() and task.exception() is not None]
        if errors:
            raise ApplicationError("shell_cleanup_failed") from errors[0]

    async def aclose(self):
        if self.closing is None:
            self.closing = asyncio.create_task(self._close())
        await asyncio.shield(self.closing)
