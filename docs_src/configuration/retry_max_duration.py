from clientx import ClientX, Retry


class ExampleAPI(ClientX, base_url="https://api.example.com", retry=Retry(max_duration=30)): ...


api = ExampleAPI(timeout=10.0)
