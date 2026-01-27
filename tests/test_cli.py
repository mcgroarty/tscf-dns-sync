"""Tests for the CLI module."""

from pathlib import Path

from tscf_dns_sync.cli import create_parser


class TestCreateParser:
    """Tests for the argument parser."""

    def test_default_config_path(self) -> None:
        """Test default config path is set."""
        parser = create_parser()
        args = parser.parse_args([])
        assert args.config == Path("config.yaml")

    def test_custom_config_path(self) -> None:
        """Test custom config path."""
        parser = create_parser()
        args = parser.parse_args(["-c", "custom.yaml"])
        assert args.config == Path("custom.yaml")

    def test_dry_run_flag(self) -> None:
        """Test dry-run flag."""
        parser = create_parser()
        args = parser.parse_args(["--dry-run"])
        assert args.dry_run is True

    def test_flush_flag(self) -> None:
        """Test flush flag."""
        parser = create_parser()
        args = parser.parse_args(["--flush"])
        assert args.flush is True

    def test_list_flag(self) -> None:
        """Test list flag."""
        parser = create_parser()
        args = parser.parse_args(["--list"])
        assert args.list_records is True

    def test_list_unmanaged_flag(self) -> None:
        """Test list-unmanaged flag."""
        parser = create_parser()
        args = parser.parse_args(["--list-unmanaged"])
        assert args.list_unmanaged is True

    def test_purge_flag(self) -> None:
        """Test purge flag."""
        parser = create_parser()
        args = parser.parse_args(["--purge"])
        assert args.purge is True

    def test_verbose_flag(self) -> None:
        """Test verbose flag."""
        parser = create_parser()
        args = parser.parse_args(["-v"])
        assert args.verbose == 1

    def test_verbose_multiple_flags(self) -> None:
        """Test multiple verbose flags increase level."""
        parser = create_parser()
        args = parser.parse_args(["-vv"])
        assert args.verbose == 2

    def test_quiet_flag(self) -> None:
        """Test quiet flag."""
        parser = create_parser()
        args = parser.parse_args(["-q"])
        assert args.quiet is True

    def test_validate_flag(self) -> None:
        """Test validate flag."""
        parser = create_parser()
        args = parser.parse_args(["--validate"])
        assert args.validate is True
