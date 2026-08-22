"""Tests for resume text extraction — encoding fallbacks and PDF handle."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.parser.resume_parser import extract_text_file, parse_resume


class TestTextExtraction:
    def test_utf8_file(self):
        with tempfile.NamedTemporaryFile(
            mode="wb", suffix=".txt", delete=False
        ) as f:
            f.write("求职意向：外贸跟单员\n技能：Python、Excel".encode("utf-8"))
            path = Path(f.name)
        try:
            text = extract_text_file(path)
            assert "外贸跟单员" in text
            assert "Python" in text
        finally:
            path.unlink()

    def test_utf8_bom_file(self):
        with tempfile.NamedTemporaryFile(
            mode="wb", suffix=".txt", delete=False
        ) as f:
            f.write("﻿简历标题\n".encode("utf-8"))
            path = Path(f.name)
        try:
            text = extract_text_file(path)
            assert "简历标题" in text
            assert "﻿" not in text  # BOM stripped
        finally:
            path.unlink()

    def test_gbk_file_fallback(self):
        """Windows Notepad GBK files must not crash with UnicodeDecodeError."""
        with tempfile.NamedTemporaryFile(
            mode="wb", suffix=".txt", delete=False
        ) as f:
            f.write("个人简历：\n教育背景：安徽农业大学".encode("gbk"))
            path = Path(f.name)
        try:
            text = extract_text_file(path)
            assert "安徽农业大学" in text
        finally:
            path.unlink()

    def test_parse_resume_txt(self):
        with tempfile.NamedTemporaryFile(
            mode="wb", suffix=".txt", delete=False
        ) as f:
            f.write("测试简历内容".encode("utf-8"))
            path = Path(f.name)
        try:
            text = parse_resume(str(path))
            assert "测试简历内容" in text
        finally:
            path.unlink()

    def test_parse_resume_missing_file(self):
        import pytest
        with pytest.raises(FileNotFoundError):
            parse_resume("/nonexistent/resume.pdf")
