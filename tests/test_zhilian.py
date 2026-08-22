"""Tests for 智联招聘 scraper — JSON parsing and URL building."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from src.scraper.zhilian import ZhilianScraper


class TestUrlBuilders:
    """Test URL construction (no network needed)."""

    def test_build_api_url_basic(self):
        url = ZhilianScraper._build_api_url("python", "北京", 1)
        assert "fe-api.zhaopin.com/c/i/sou" in url
        # Known city → numeric jl code (北京=530)
        assert "jl=530" in url
        assert "kw=" in url
        assert "p=1" in url

    def test_build_api_url_unknown_city_uses_chinese_name(self):
        from src.scraper.zhilian import _resolve_city_param

        assert _resolve_city_param("北京") == "530"
        assert _resolve_city_param("苏州") == "639"
        assert _resolve_city_param("合肥") == "664"
        # Unmapped city falls back to the Chinese name (documented as working)
        assert _resolve_city_param("三线城市甲") == "三线城市甲"
        assert _resolve_city_param("") == ""

    def test_build_api_url_with_special_chars(self):
        url = ZhilianScraper._build_api_url("C++/C#", "上海", 3)
        assert "fe-api.zhaopin.com/c/i/sou" in url
        assert "p=3" in url

    def test_build_search_url_basic(self):
        url = ZhilianScraper._build_search_url("python", "北京", 1)
        assert "zhaopin.com/sou/" in url
        assert "jl=" in url
        assert "kw=" in url

    def test_build_search_url_page(self):
        url = ZhilianScraper._build_search_url("python", "北京", 5)
        assert "p=5" in url


class TestApiItemParsing:
    """Test JSON response item → Job model conversion."""

    def test_parse_basic_item(self):
        scraper = ZhilianScraper()
        scraper._current_keyword = "python"
        item = {
            "title": "Python开发工程师",
            "companyName": "某科技有限公司",
            "salary": "15k-25k",
            "city": "北京",
            "workingExp": "3-5年",
            "eduLevel": "本科",
            "number": "CC123456",
        }
        job = scraper._parse_api_item(item)
        assert job is not None
        assert job.title == "Python开发工程师"
        assert job.company_name == "某科技有限公司"
        assert job.salary == "15k-25k"
        assert job.location == "北京"
        assert job.experience == "3-5年"
        assert job.education == "本科"
        assert job.source == "zhilian_api"
        assert job.search_keyword == "python"
        assert "CC123456" in job.platform_url

    def test_parse_item_alt_field_names(self):
        """Handle alternative JSON field naming conventions."""
        scraper = ZhilianScraper()
        item = {
            "jobName": "数据分析师",
            "company": "数据科技",
            "salaryDesc": "20k-35k",
            "areaDistrict": "上海·浦东",
            "experience": "1-3年",
            "education": "硕士",
            "positionURL": "https://jobs.zhaopin.com/CC789.htm",
        }
        job = scraper._parse_api_item(item)
        assert job is not None
        assert job.title == "数据分析师"
        assert job.company_name == "数据科技"
        assert job.salary == "20k-35k"
        assert job.location == "上海·浦东"
        assert job.platform_url == "https://jobs.zhaopin.com/CC789.htm"

    def test_parse_item_missing_title_returns_none(self):
        scraper = ZhilianScraper()
        item = {
            "companyName": "某公司",
            "salary": "10k",
        }
        job = scraper._parse_api_item(item)
        assert job is None

    def test_parse_item_missing_company_returns_none(self):
        scraper = ZhilianScraper()
        item = {
            "title": "某岗位",
            "salary": "10k",
        }
        job = scraper._parse_api_item(item)
        assert job is None

    def test_parse_item_empty_fields_default_to_empty_string(self):
        scraper = ZhilianScraper()
        item = {
            "title": "测试岗位",
            "companyName": "测试公司",
        }
        job = scraper._parse_api_item(item)
        assert job is not None
        assert job.salary == ""
        assert job.location == ""
        assert job.experience == ""
        assert job.education == ""

    def test_parse_item_with_description(self):
        scraper = ZhilianScraper()
        item = {
            "title": "工程师",
            "companyName": "科技公司",
            "description": "负责Python后端开发，参与微服务架构设计",
        }
        job = scraper._parse_api_item(item)
        assert job is not None
        assert "Python后端开发" in job.description

    def test_parse_item_no_number_no_url(self):
        scraper = ZhilianScraper()
        item = {
            "title": "工程师",
            "companyName": "科技公司",
        }
        job = scraper._parse_api_item(item)
        assert job is not None
        assert job.platform_url == ""

    def test_parse_nested_fields(self):
        """fe-api nests values as {name}/{display} dicts — must be unwrapped.

        Previously the flat .get() either returned a dict (stringified into
        garbage like "{'name': '3-5年'}") or None (dropping the whole job).
        """
        scraper = ZhilianScraper()
        item = {
            "jobName": "外贸跟单员",
            "company": {"name": "苏州某贸易有限公司", "type": {"name": "民营企业"}},
            "salary": "6k-8k·13薪",
            "city": {"display": "苏州", "code": 639},
            "workingExp": {"name": "1-3年", "code": 102},
            "eduLevel": {"name": "本科", "code": 203},
            "jobHref": "https://jobs.zhaopin.com/CC100.htm",
            "number": "CC100",
        }
        job = scraper._parse_api_item(item)
        assert job is not None
        assert job.title == "外贸跟单员"
        assert job.company_name == "苏州某贸易有限公司"
        assert job.location == "苏州"
        assert job.experience == "1-3年"
        assert job.education == "本科"
        assert job.platform_url == "https://jobs.zhaopin.com/CC100.htm"

    def test_parse_nested_company_key(self):
        """companyName key absent but company:{name} present → not dropped."""
        scraper = ZhilianScraper()
        item = {
            "jobName": "数据分析师",
            "company": {"name": "某科技公司"},
        }
        job = scraper._parse_api_item(item)
        assert job is not None
        assert job.company_name == "某科技公司"

    def test_parse_numeric_salary(self):
        scraper = ZhilianScraper()
        item = {
            "jobName": "工程师",
            "companyName": "公司",
            "salary60": 20000,
        }
        job = scraper._parse_api_item(item)
        assert job is not None
        assert job.salary == "20000"


class TestIntegration:
    """Tests that need the real scraper instance (no network)."""

    def test_scraper_instantiation(self):
        scraper = ZhilianScraper()
        assert scraper.platform_name == "zhilian_api"
        assert scraper._session is None

    def test_scraper_base_class(self):
        from src.scraper.base import BaseScraper
        scraper = ZhilianScraper()
        assert isinstance(scraper, BaseScraper)
