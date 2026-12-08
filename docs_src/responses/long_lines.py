from collections.abc import Iterator

from clientx import ClientX, method


class ExportsAPI(ClientX):
    @method.get("/exports/{export_id}", decoder=lambda response: response.iter_lines(max_line_length=None))
    def export_rows(self, export_id: str) -> Iterator[str]: ...


with ExportsAPI("https://api.example.com") as api:
    for row in api.export_rows("2026-12"):
        print(len(row))
