from typing import Annotated

from clientx import ClientX, Header, Resource, method


class Reports(Resource, prefix="/reports", headers={"X-API-Version": "2"}):
    @method.get("/{report_id}")
    def retrieve(self, report_id: int) -> dict[str, object]: ...

    @method.get("/{report_id}/export", headers={"Accept": "text/csv"})
    def export(self, report_id: int, accept: Annotated[str | None, Header()] = None) -> str: ...


class ExampleAPI(ClientX, base_url="https://api.example.com", headers={"X-API-Version": "1"}):
    reports = Reports()


api = ExampleAPI()
csv = api.reports.export(7)  # X-API-Version: 2, Accept: text/csv
tsv = api.reports.export(7, accept="text/tab-separated-values")  # the argument wins
