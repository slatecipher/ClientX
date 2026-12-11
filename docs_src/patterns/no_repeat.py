from typing import Annotated

from clientx import ClientX, Json, Retry, method
from pydantic import BaseModel


class Payment(BaseModel):
    id: str
    amount: int


class PaymentsAPI(ClientX, base_url="https://api.example.com", retry=Retry(total=3, status_forcelist={502, 503, 504})):
    @method.get("/payments")
    def payments(self) -> list[Payment]:
        """List payments. Retried by the client's policy."""
        ...

    @method.post("/payments", retry=False)
    def create_payment(self, amount: Annotated[int, Json()]) -> Payment:
        """Create a payment. Never sent twice."""
        ...


with PaymentsAPI() as api:
    payment = api.create_payment(1000)
