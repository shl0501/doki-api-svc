"""애플 JWS 검증기 — 테스트용 인증서 체인을 만들어 **실제 라이브러리 경로**로 검증한다.

애플 루트 대신 여기서 만든 루트를 믿게 하고, 중간·말단 인증서에 애플이 요구하는 OID
(1.2.840.113635.100.6.2.1 · 1.2.840.113635.100.6.11.1)를 단다. 라우트 테스트는 검증기를
대역으로 바꾸므로, 라이브러리를 맞게 쓰는지는 여기서만 본다.
"""

from __future__ import annotations

import base64
import time
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from app.services.payment.iap.apple import APPLE_ROOT_CA_G3, AppleVerifier
from app.services.payment.iap.errors import IapInvalidPurchase

BUNDLE = "com.dokilabs.dokilabs"
APP_APPLE_ID = 1234567890
INTERMEDIATE_OID = x509.ObjectIdentifier("1.2.840.113635.100.6.2.1")
LEAF_OID = x509.ObjectIdentifier("1.2.840.113635.100.6.11.1")


def _name(cn: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _cert(subject, issuer, public_key, signing_key, *, ca: bool, extra_oid=None, issuer_key=None):
    now = datetime.now(timezone.utc)
    builder = (
        x509.CertificateBuilder()
        .subject_name(_name(subject))
        .issuer_name(_name(issuer))
        .public_key(public_key)
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=30))
        .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=not ca,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=ca,
                crl_sign=ca,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(public_key), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(
                (issuer_key or signing_key).public_key()
            ),
            critical=False,
        )
    )
    if extra_oid is not None:
        builder = builder.add_extension(
            x509.UnrecognizedExtension(extra_oid, b"\x05\x00"), critical=False
        )
    return builder.sign(signing_key, hashes.SHA256())


class Chain:
    def __init__(self) -> None:
        self.root_key = ec.generate_private_key(ec.SECP256R1())
        self.inter_key = ec.generate_private_key(ec.SECP256R1())
        self.leaf_key = ec.generate_private_key(ec.SECP256R1())
        self.root = _cert("Test Root", "Test Root", self.root_key.public_key(), self.root_key, ca=True)
        self.inter = _cert(
            "Test WWDR", "Test Root", self.inter_key.public_key(), self.root_key,
            ca=True, extra_oid=INTERMEDIATE_OID,
        )
        self.leaf = _cert(
            "Test Leaf", "Test WWDR", self.leaf_key.public_key(), self.inter_key,
            ca=False, extra_oid=LEAF_OID,
        )

    @property
    def root_der(self) -> bytes:
        return self.root.public_bytes(serialization.Encoding.DER)

    def sign(self, payload: dict) -> str:
        x5c = [
            base64.b64encode(c.public_bytes(serialization.Encoding.DER)).decode()
            for c in (self.leaf, self.inter, self.root)
        ]
        return jwt.encode(payload, self.leaf_key, algorithm="ES256", headers={"x5c": x5c})


@pytest.fixture(scope="module")
def chain() -> Chain:
    return Chain()


def _transaction(**overrides) -> dict:
    payload = {
        "transactionId": "2000000123456789",
        "originalTransactionId": "2000000123456789",
        "bundleId": BUNDLE,
        "productId": "com.dokilabs.credits.110",
        "purchaseDate": int(time.time() * 1000),
        "quantity": 1,
        "type": "Consumable",
        "inAppOwnershipType": "PURCHASED",
        "signedDate": int(time.time() * 1000),
        "environment": "Sandbox",
        "storefront": "KOR",
        "currency": "KRW",
        "price": 1000000,
    }
    payload.update(overrides)
    return payload


def _verifier(chain: Chain, environment="Production") -> AppleVerifier:
    return AppleVerifier(
        bundle_id=BUNDLE,
        environment=environment,
        app_apple_id=APP_APPLE_ID,
        root_certificates=[chain.root_der],
    )


def test_bundled_root_is_apple_root_ca_g3():
    cert = x509.load_der_x509_certificate(APPLE_ROOT_CA_G3.read_bytes())
    assert cert.fingerprint(hashes.SHA256()).hex().upper() == (
        "63343ABFB89A6A03EBB57E9B3F5FA7BE7C4F5C756F3017B3A8C488C3653E9179"
    )


def test_production_server_accepts_sandbox_transaction_and_records_environment(chain):
    result = _verifier(chain).verify_transaction(chain.sign(_transaction()))

    purchase = result.purchase
    assert purchase.transaction_key == "2000000123456789"
    assert purchase.product_id == "com.dokilabs.credits.110"
    assert purchase.environment == "Sandbox"
    assert purchase.currency == "KRW"
    assert purchase.amount == 1000
    assert result.transaction_type == "Consumable"
    assert result.revoked is False


def test_production_transaction_is_accepted(chain):
    token = chain.sign(_transaction(environment="Production", appAppleId=APP_APPLE_ID))
    assert _verifier(chain).verify_transaction(token).purchase.environment == "Production"


def test_sandbox_server_refuses_production_transaction(chain):
    token = chain.sign(_transaction(environment="Production"))
    with pytest.raises(IapInvalidPurchase):
        _verifier(chain, environment="Sandbox").verify_transaction(token)


def test_other_bundle_is_refused(chain):
    with pytest.raises(IapInvalidPurchase):
        _verifier(chain).verify_transaction(chain.sign(_transaction(bundleId="com.evil.app")))


def test_chain_from_an_untrusted_root_is_refused(chain):
    forged = Chain()
    with pytest.raises(IapInvalidPurchase):
        _verifier(chain).verify_transaction(forged.sign(_transaction()))


def test_real_apple_root_does_not_trust_a_self_made_chain(chain):
    verifier = AppleVerifier(bundle_id=BUNDLE, environment="Production", app_apple_id=APP_APPLE_ID)
    with pytest.raises(IapInvalidPurchase):
        verifier.verify_transaction(chain.sign(_transaction()))


def test_tampered_payload_is_refused(chain):
    header, _payload, signature = chain.sign(_transaction()).split(".")
    body = base64.urlsafe_b64encode(
        jwt.utils.force_bytes(
            __import__("json").dumps(_transaction(productId="com.dokilabs.credits.6500"))
        )
    ).rstrip(b"=").decode()
    with pytest.raises(IapInvalidPurchase):
        _verifier(chain).verify_transaction(f"{header}.{body}.{signature}")


def test_refund_notification_decodes_nested_transaction(chain):
    signed_tx = chain.sign(_transaction(revocationDate=int(time.time() * 1000), revocationReason=0))
    # 샌드박스 알림에는 appAppleId 가 없다 — 운영 검증기가 거절해도 샌드박스로 받아야 한다.
    payload = {
        "notificationType": "REFUND",
        "notificationUUID": "6f1c0d2e-0000-0000-0000-000000000000",
        "version": "2.0",
        "signedDate": int(time.time() * 1000),
        "data": {
            "bundleId": BUNDLE,
            "environment": "Sandbox",
            "signedTransactionInfo": signed_tx,
        },
    }
    notification = _verifier(chain).verify_notification(chain.sign(payload))

    assert notification.notification_type == "REFUND"
    assert notification.environment == "Sandbox"
    assert notification.transaction is not None
    assert notification.transaction.revoked is True
    assert notification.transaction.purchase.transaction_key == "2000000123456789"
