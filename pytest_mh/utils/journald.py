from __future__ import annotations

import re
from typing import Any

from pytest_mh.cli import CLIBuilder, CLIBuilderArgs

from .. import MultihostArtifactsType, MultihostHost, MultihostUtility
from ..conn import ProcessLogLevel, ProcessResult

__all__ = ["JournaldUtils"]


class JournaldUtils(MultihostUtility[MultihostHost]):
    """
    Perform journald related tasks.
    """

    def __init__(self, host: MultihostHost) -> None:
        """
        :param host: Remote host instance.
        :type host: MultihostHost
        """
        super().__init__(host)

        self.host: MultihostHost = host

        self._cursor: str | None = None
        """Journal cursor at which the current journal window starts, set by :meth:`clear`."""

    @property
    def now(self) -> int:
        """
        :return: Current UNIX timestamp (UTC seconds) from the host clock.
        :rtype: int
        """
        return int(self.host.conn.exec(["date", "+%s"], log_level=ProcessLogLevel.Error).stdout.strip())

    def get_artifacts_list(self, host: MultihostHost, artifacts_type: MultihostArtifactsType) -> set[str]:
        """
        Dump journald into file that can be collected.

        :param host: Host where the artifacts are being collected.
        :type host: MultihostHost
        :param artifacts_type: Type of artifacts that are being collected.
        :type artifacts_type: MultihostArtifactsType
        :return: List of artifacts to collect.
        :rtype: set[str]
        """
        test_start = self.host.test_start_timestamp

        self.host.conn.run(f"journalctl --since @{test_start} > /var/log/journald.log")
        return {"/var/log/journald.log"}

    def clear(self) -> None:
        """
        Reset the journal window used by :meth:`journalctl` to the current journal position.

        The window is anchored at a journal cursor, which is a monotonic position in
        the journal. Unlike time-based windowing, it is not affected by changes of the
        host clock, which may step by hours during a test run and make a wall-clock
        window match entries of previous tests. If the cursor cannot be read,
        :meth:`journalctl` falls back to the test start time.
        """
        result = self.host.conn.exec(
            ["journalctl", "--lines=1", "--output=json", "--show-cursor", "--no-pager"],
            raise_on_error=False,
            log_level=ProcessLogLevel.Error,
        )

        match = re.search(r"^-- cursor: (.+)$", result.stdout, re.MULTILINE)
        if match is None:
            self.logger.warning(
                f"Unable to read journal cursor (rc={result.rc}, stdout={result.stdout!r}, "
                f"stderr={result.stderr!r}); falling back to the test start time."
            )
            self._cursor = None
        else:
            self._cursor = match.group(1)

    def journalctl(
        self,
        current: bool = True,
        *,
        unit: str | None = None,
        lines: int | None = None,
        since: str | None = None,
        reverse: bool = False,
        grep: str | None = None,
        output: str | None = None,
        identifier: str | None = None,
        system: bool = False,
        user: bool = False,
        args: list[Any] | None = None,
    ) -> ProcessResult:
        """
        Execute journalctl with given arguments. Show messages only for current test run, by default.
        Note that raise_on_error is False and the command may return non-zero return code.

        :param current: Show messages only for entries written during the current test
            run, defaults to True. The window starts at the journal cursor captured by
            :meth:`clear`, or at the test start time if :meth:`clear` was not called.
        :type current: bool, optional
        :param unit: Show messages for the specified systemd unit, defaults to None
        :type unit: str | None, optional
        :param lines: Show the most recent journal events and limit the number of events shown, defaults to None
        :type lines: int | None, optional
        :param since: Start showing entries on or newer than the specified date, defaults to None
        :type since: str | None, optional
        :param reverse: Reverse output so that the newest entries are displayed first, defaults to False
        :type reverse: bool, optional
        :param grep: Filter output to entries where the MESSAGE= field matches specified regex, defaults to None
        :type grep: str | None, optional
        :param output: Controls the formatting of the journal entries, defaults to None
        :type output: str | None, optional
        :param identifier: Show messages for the specified syslog identifier SYSLOG_IDENTIFIER, defaults to None
        :type identifier: str | None, optional
        :param system: Show messages from system services and the kernel, defaults to False
        :type system: bool, optional
        :param user: Show messages from service of current user, defaults to False
        :type user: bool, optional
        :param args: Additional options, defaults to None
        :type args: list[Any] | None, optional
        :return: SSH process result
        :rtype: ProcessResult
        """
        cli: CLIBuilder = self.host.cli
        after_cursor: str | None = None

        if current and not since:
            if self._cursor is not None:
                # Entries are matched by their position in the journal, not by their
                # timestamps, so the window stays correct even if the host clock is
                # changed during the test run.
                after_cursor = self._cursor
            else:
                since = f"@{self.host.test_start_timestamp}"

        args = args if args else []
        builder: CLIBuilderArgs = {
            "unit": (cli.option.VALUE, unit),
            "lines": (cli.option.VALUE, lines),
            "since": (cli.option.VALUE, since),
            "after-cursor": (cli.option.VALUE, after_cursor),
            "reverse": (cli.option.SWITCH, reverse),
            "grep": (cli.option.VALUE, grep),
            "output": (cli.option.VALUE, output),
            "identifier": (cli.option.VALUE, identifier),
            "system": (cli.option.SWITCH, system),
            "user": (cli.option.SWITCH, user),
            "no-pager": (cli.option.SWITCH, True),
        }

        return self.host.conn.exec(["journalctl"] + cli.args(builder) + args, raise_on_error=False)

    def is_match(self, pattern: str, unit: str | None = None) -> bool:
        """
        Search the logs for a pattern.

        :param pattern: Pattern to be searched for
        :type pattern: str
        :param unit: Search only messages for given systemd unit, defaults to None
        :type unit: str | None, optional
        :return: True, if pattern found
        :rtype: bool
        """
        return self.journalctl(grep=pattern, unit=unit).rc == 0

    def count(self, pattern: str, unit: str | None = None) -> int:
        """
        Search the logs for a pattern and return number of occurrences.

        :param pattern: Pattern to be searched for
        :type pattern: str
        :param unit: Search only messages for given systemd unit, defaults to None
        :type unit: str | None, optional
        :return: Number of occurrences of the pattern
        :rtype: int
        """
        process = self.journalctl(grep=pattern, unit=unit)
        return len(process.stdout_lines) if process.rc == 0 else 0
