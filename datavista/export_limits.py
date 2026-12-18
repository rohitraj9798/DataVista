"""Resource limits shared by bounded export paths."""

import io


MAX_EXPORT_BYTES = 4 * 1024 * 1024
MAX_ANALYTICS_EXPORT_ROWS = 10_000
MAX_REPORT_EXPORT_ROWS = 10_000
MAX_EXCEL_EXPORT_ROWS = 5_000
MAX_PDF_SOURCE_ROWS = 10_000


class ExportLimitExceeded(Exception):
    """Raised when a bounded report or export exceeds its serverless limits."""


def row_limit_message(export_type, limit):
    guidance = (
        "Apply a narrower date range or dimension filter and try again."
        if export_type == "CSV"
        else (
            "Use a smaller dataset that fits this limit; report calculations "
            "scan the selected dataset before applying date filters."
        )
    )
    subject = "report" if export_type == "report" else f"{export_type} export"
    return (
        f"This {subject} is limited to {limit:,} source rows. "
        f"{guidance} Results are not silently truncated."
    )


def byte_limit_message():
    return (
        "The generated export exceeds the 4 MiB response limit. Narrow the "
        "date range or filters and try again; exports are not silently truncated."
    )


class BoundedStringIO(io.StringIO):
    def __init__(self, max_bytes=MAX_EXPORT_BYTES):
        super().__init__(newline="")
        self.max_bytes = max_bytes
        self.bytes_written = 0

    def write(self, value):
        size = len(value.encode("utf-8"))
        if self.bytes_written + size > self.max_bytes:
            raise ExportLimitExceeded(byte_limit_message())
        written = super().write(value)
        self.bytes_written += size
        return written


class BoundedBinaryWriter:
    def __init__(self, stream, max_bytes=MAX_EXPORT_BYTES):
        self.stream = stream
        self.max_bytes = max_bytes

    def write(self, value):
        position = self.stream.tell()
        self.stream.seek(0, io.SEEK_END)
        current_size = self.stream.tell()
        self.stream.seek(position)
        if max(current_size, position + len(value)) > self.max_bytes:
            raise ExportLimitExceeded(byte_limit_message())
        return self.stream.write(value)

    def __getattr__(self, name):
        return getattr(self.stream, name)
