from clientx import ClientX, Retry


class ExampleAPI(ClientX, base_url="https://api.example.com", retry=Retry()): ...


patient = ExampleAPI(retry=Retry(total=10))
no_retries = ExampleAPI(retry=False)
