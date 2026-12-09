from clientx import ClientX, Retry


class ExampleAPI(
    ClientX, base_url="https://api.example.com", retry=Retry(total=5, status_forcelist={502, 503, 504})
): ...


api = ExampleAPI()
