from clientx import ClientX


class ExampleAPI(ClientX, base_url="https://api.example.com"): ...


# A script: the block closes the client, even after an exception.
with ExampleAPI() as api:
    print(api.base_url)

# A long-lived client, such as a web app's: create it once, close it at shutdown.
shared = ExampleAPI()
shared.close()
