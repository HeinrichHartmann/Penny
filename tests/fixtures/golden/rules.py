"""Self-contained rules for the golden dataset. Order decides; first match wins."""

from penny.classify import contains, rule


@rule("transfer/internal")
def internal_transfer(tx):
    return contains(tx.memo, "Umbuchung")


@rule("income/salary")
def salary(tx):
    return contains(tx.payee, "Employer")


@rule("income/freelance")
def freelance(tx):
    return contains(tx.payee, "Freelance")


@rule("housing/rent")
def rent(tx):
    return contains(tx.payee, "Landlord")


@rule("food/groceries")
def groceries(tx):
    return contains(tx.payee, "Grocery")


@rule("fitness/gym")
def gym(tx):
    return contains(tx.payee, "Gym")


@rule("utilities/phone")
def phone(tx):
    return contains(tx.payee, "Phone")


@rule("insurance/general")
def insurance(tx):
    return contains(tx.payee, "Insurance")


TRANSFER_PREFIX = "transfer/"
TRANSFER_WINDOW_DAYS = 3


def in_same_transfer_group(a, b):
    return a.account_id != b.account_id and a.amount_cents == -b.amount_cents
