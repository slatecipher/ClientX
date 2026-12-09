from typing import Annotated

from clientx import ClientX, Json, Retry, method
from pydantic import BaseModel


class Payment(BaseModel):
    id: str
    amount: int


class PaymentsAPI(ClientX, base_url="https://api.example.com", retry=Retry()):
    @method.get("/payments", retry=Retry(total=5, status_forcelist={502, 503, 504}))
    def list_payments(self) -> list[Payment]: ...

    @method.post("/payments", retry=False)
    def create_payment(self, amount: Annotated[int, Json()]) -> Payment: ...


api = PaymentsAPI()
