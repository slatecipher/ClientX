from clientx import ClientX, Retry, RetryTransport


class ExampleAPI(ClientX): ...


api = ExampleAPI(
    "https://api.example.com",
    transport=RetryTransport(retry=Retry(total=5, status_forcelist={502, 503, 504})),
)
