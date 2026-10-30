from sqlmodel import SQLModel

from app.models.ids import id_field


class AwsCredentialsInput(SQLModel):
    access_key_id: str
    secret_access_key: str
    region: str


class AwsCredentials(AwsCredentialsInput, table=True):
    __tablename__ = "aws_credentials"

    id: str = id_field()
