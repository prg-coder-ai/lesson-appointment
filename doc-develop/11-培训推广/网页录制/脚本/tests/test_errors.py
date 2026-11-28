# -*- coding: utf-8 -*-
import unittest

from app.errors import (
    AssertionFailed,
    ConfigError,
    DialogMismatch,
    EnvironmentUnavailable,
    FailureKind,
    ManualInterventionRequired,
    PageOrDataMismatch,
    PostProcessFailure,
    RecordingError,
    exit_code_for,
)
from app.exit_codes import ExitCode


class ErrorsTest(unittest.TestCase):
    def test_kind_and_exit_code_matrix(self):
        cases = [
            (ConfigError, FailureKind.CONFIG, ExitCode.CONFIG_ERROR, False),
            (EnvironmentUnavailable, FailureKind.ENV, ExitCode.ENV_UNAVAILABLE, True),
            (PageOrDataMismatch, FailureKind.PAGE_OR_DATA, ExitCode.RECORD_FAILED, True),
            (AssertionFailed, FailureKind.ASSERTION, ExitCode.RECORD_FAILED, True),
            (DialogMismatch, FailureKind.DIALOG, ExitCode.RECORD_FAILED, True),
            (ManualInterventionRequired, FailureKind.MANUAL, ExitCode.RECORD_FAILED, False),
            (PostProcessFailure, FailureKind.POSTPROCESS, ExitCode.POSTPROCESS_FAILED, True),
        ]
        self.assertEqual(len(cases), 7)
        for cls, kind, code, retryable in cases:
            exc = cls("boom")
            self.assertEqual(exc.kind, kind)
            self.assertEqual(exc.exit_code, code)
            self.assertEqual(exc.retryable, retryable)
            self.assertEqual(exit_code_for(exc), int(code))

    def test_interrupt_maps_130(self):
        self.assertEqual(exit_code_for(KeyboardInterrupt()), int(ExitCode.INTERRUPTED))

    def test_unknown_exception_is_record_failed(self):
        self.assertEqual(exit_code_for(RuntimeError("x")), int(ExitCode.RECORD_FAILED))

    def test_evidence_and_selector(self):
        exc = RecordingError("boom", step_index=3, selector="#x", evidence=["a.png"])
        self.assertEqual(exc.step_index, 3)
        self.assertEqual(exc.selector, "#x")
        self.assertEqual(len(exc.evidence), 1)

    def test_to_dict(self):
        data = ConfigError("bad", step_index=1).to_dict()
        self.assertEqual(data["kind"], "config")
        self.assertEqual(data["exitCode"], 2)


if __name__ == "__main__":
    unittest.main()