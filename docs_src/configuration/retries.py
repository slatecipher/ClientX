from clientx import ClientX, Retry


class ExampleAPI(ClientX, base_url="https://api.example.com", retry=Retry()): ...


api = ExampleAPI()
