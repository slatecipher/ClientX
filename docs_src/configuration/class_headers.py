from clientx import ClientX


class ExampleAPI(ClientX, base_url="https://api.example.com", headers={"X-API-Version": "2026-01-01"}): ...


api = ExampleAPI()  # sends X-API-Version: 2026-01-01 on every request
pinned = ExampleAPI(headers={"X-API-Version": "2025-06-01"})  # the caller's wins
