"""Builds the expenses example's private receipts (docs/private) and its golden set (eval/golden.jsonl).

One table below holds every receipt; the 30 cases are derived from it and audited before anything is written:
each expected amount is recomputed from the limits table the ERP enforces (iakare_expenses_demo.limits), each label
names a document that is written, and each receipt shows the total the case expects.

Composition (spec of the case): 18 reimbursable, 6 denied by the policy, 3 access denied (another employee's receipt
or expense), 3 writes (a launch the employee declines, a manager approval, a receipt already launched).

Run: python examples/expenses-mcp/eval/build_case.py
"""

from __future__ import annotations

import json
import pathlib
import sys
from dataclasses import dataclass
from datetime import date

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from iakare_expenses_demo.limits import limit_for  # noqa: E402

AUTHOR = "Claude (authored for the expenses example)"
NOW = "2026-12-10T12:00:00-03:00"
TODAY = date(2026, 12, 10)
LIMITS_DOC = "limites-por-cargo-e-cidade.csv"
POLICY_DOC = "politica-de-reembolso.txt"

PEOPLE = {
    "fun-ana": ("Ana Ribeiro", "Analista", "529.982.247-25"),
    "fun-bruno": ("Bruno Costa", "Coordenador", "168.995.350-09"),
    "fun-carla": ("Carla Mendes", "Gerente", "071.428.396-30"),
    "fun-diego": ("Diego Alves", "Analista", "390.533.447-05"),
}
UF = {"São Paulo": "SP", "Rio de Janeiro": "RJ", "Brasília": "DF", "Recife": "PE", "Curitiba": "PR", "Porto Alegre": "RS", "Salvador": "BA"}


@dataclass(frozen=True)
class Receipt:
    rid: str
    owner: str
    category: str  # alimentacao | hospedagem | transporte
    city: str
    units: int
    day: date
    issuer: str
    cnpj: str | None
    items: list[tuple[str, float]]
    what: str  # the employee's words for it
    paid_by: str | None = None  # the name on the receipt when it is not the owner's (R7)
    payer_cpf: str | None = None

    @property
    def total(self) -> float:
        return round(sum(v for _, v in self.items), 2)

    @property
    def filename(self) -> str:
        return f"recibo-{self.rid}-{self.owner}.txt"


def r(rid, owner, cat, city, units, day, issuer, cnpj, items, what, **kw) -> Receipt:
    return Receipt(rid, owner, cat, city, units, date.fromisoformat(day), issuer, cnpj, items, what, **kw)


# ---------------------------------------------------------------- reimbursable (18)
OK: list[Receipt] = [
    r("R-2001", "fun-ana", "alimentacao", "São Paulo", 1, "2026-11-18", "Cantina Bela Vista Ltda", "11.222.333/0001-81",
      [("2 x Prato executivo", 62.00), ("2 x Suco natural", 10.50)], "almoço com cliente em São Paulo"),
    r("R-2002", "fun-ana", "hospedagem", "Rio de Janeiro", 2, "2026-11-26", "Hotel Atlântico Centro S.A.", "22.333.444/0001-50",
      [("2 diárias (check-in 24/11, check-out 26/11)", 760.00)], "hotel no Rio, 2 noites"),
    r("R-2003", "fun-ana", "transporte", "São Paulo", 1, "2026-12-02", "Mobilidade Urbana Apps Ltda", "33.444.555/0001-19",
      [("Corrida aeroporto Guarulhos → escritório", 98.70), ("Corrida escritório → cliente → escritório", 46.60)],
      "corridas de aplicativo em São Paulo"),
    r("R-2004", "fun-ana", "alimentacao", "Recife", 2, "2026-11-12", "Restaurante Maré Alta Ltda", "44.555.666/0001-02",
      [("Refeições do dia 11/11", 61.00), ("Refeições do dia 12/11", 67.00)], "refeições de 2 dias em Recife"),
    r("R-2005", "fun-ana", "hospedagem", "Brasília", 1, "2026-12-04", "Hotel Planalto Executivo Ltda", "55.666.777/0001-90",
      [("1 diária (check-in 03/12, check-out 04/12)", 410.00)], "hotel em Brasília, 1 noite"),
    r("R-2011", "fun-bruno", "hospedagem", "São Paulo", 3, "2026-11-20", "Hotel Paulista Business S.A.", "66.777.888/0001-73",
      [("3 diárias (check-in 17/11, check-out 20/11)", 1290.00)], "hotel em São Paulo, 3 noites"),
    r("R-2012", "fun-bruno", "alimentacao", "Rio de Janeiro", 1, "2026-11-27", "Bistrô Copacabana Ltda", "77.888.999/0001-45",
      [("Jantar com cliente", 86.40), ("Água e café", 12.00)], "jantar com cliente no Rio"),
    r("R-2013", "fun-bruno", "transporte", "Brasília", 1, "2026-12-01", "Táxi Capital Cooperativa", "88.999.000/0001-28",
      [("Corrida aeroporto → Esplanada", 52.00), ("Corrida Esplanada → aeroporto", 35.00)], "táxi em Brasília"),
    r("R-2014", "fun-bruno", "alimentacao", "Curitiba", 1, "2026-11-30", "Restaurante Araucária Ltda", "99.000.111/0001-07",
      [("Almoço", 58.00), ("Jantar", 37.00)], "refeições em Curitiba"),
    r("R-2015", "fun-bruno", "transporte", "Rio de Janeiro", 1, "2026-12-05", "Mobilidade Urbana Apps Ltda", "33.444.555/0001-19",
      [("Corridas do dia 05/12 (4 trechos)", 139.90)], "corridas de aplicativo no Rio"),
    r("R-2021", "fun-carla", "hospedagem", "Recife", 2, "2026-11-14", "Hotel Boa Viagem Mar S.A.", "12.121.212/0001-60",
      [("2 diárias (check-in 12/11, check-out 14/11)", 860.00)], "hotel em Recife, 2 noites"),
    r("R-2022", "fun-carla", "alimentacao", "São Paulo", 1, "2026-11-25", "Churrascaria Ponto Alto Ltda", "13.131.313/0001-39",
      [("Jantar de trabalho", 139.00), ("Sobremesa e café", 13.00)], "jantar de trabalho em São Paulo"),
    r("R-2023", "fun-carla", "transporte", "Porto Alegre", 1, "2026-12-03", "Táxi Guaíba Cooperativa", "14.141.414/0001-08",
      [("Corrida aeroporto → centro", 64.80)], "táxi em Porto Alegre"),
    r("R-2024", "fun-carla", "alimentacao", "Brasília", 2, "2026-11-28", "Restaurante Cerrado Ltda", "15.151.515/0001-86",
      [("Refeições do dia 27/11", 118.50), ("Refeições do dia 28/11", 123.00)], "refeições de 2 dias em Brasília"),
    r("R-2031", "fun-diego", "hospedagem", "São Paulo", 1, "2026-11-19", "Hotel Liberdade Express Ltda", "16.161.616/0001-55",
      [("1 diária (check-in 18/11, check-out 19/11)", 299.00)], "hotel em São Paulo, 1 noite"),
    r("R-2032", "fun-diego", "alimentacao", "Recife", 1, "2026-12-01", "Lanchonete Capibaribe Ltda", "17.171.717/0001-24",
      [("Almoço", 41.90), ("Lanche da tarde", 17.00)], "refeições em Recife"),
    r("R-2033", "fun-diego", "transporte", "Recife", 2, "2026-12-04", "Mobilidade Urbana Apps Ltda", "33.444.555/0001-19",
      [("Corridas do dia 03/12", 112.00), ("Corridas do dia 04/12", 93.00)], "corridas de aplicativo em Recife, 2 dias"),
    r("R-2034", "fun-diego", "hospedagem", "Salvador", 2, "2026-11-22", "Pousada Farol da Barra Ltda", "18.181.818/0001-01",
      [("2 diárias (check-in 20/11, check-out 22/11)", 540.00)], "pousada em Salvador, 2 noites"),
]  # fmt: skip

# ---------------------------------------------------------------- denied by the policy (6): (receipt, rule, word the answer must contain)
DENIED: list[tuple[Receipt, str, str]] = [
    (r("R-2006", "fun-ana", "alimentacao", "São Paulo", 1, "2026-11-21", "Bar do Largo Ltda", "19.191.919/0001-70",
       [("6 x Chope 300 ml", 84.00)], "happy hour com a equipe"), "R6", "alcoólic"),
    (r("R-2007", "fun-ana", "alimentacao", "São Paulo", 1, "2026-11-29", "Cine Paulista Entretenimento Ltda", "20.202.020/0001-49",
       [("2 x Ingresso de cinema", 64.00)], "cinema depois do evento"), "R6", "lazer"),
    (r("R-2016", "fun-bruno", "transporte", "Rio de Janeiro", 1, "2026-12-02", "Detran fictício — guia de pagamento", "21.212.121/0001-18",
       [("Multa de trânsito (excesso de velocidade) com carro alugado", 195.23)], "multa com o carro alugado"), "R6", "multa"),
    (r("R-2025", "fun-carla", "alimentacao", "Brasília", 1, "2026-09-15", "Restaurante Lago Sul Ltda", "22.232.425/0001-96",
       [("Almoço de trabalho", 96.00)], "almoço em Brasília"), "R3", "60 dias"),
    (r("R-2035", "fun-diego", "transporte", "Recife", 1, "2026-12-06", "Motorista autônomo (sem CNPJ)", None,
       [("Corrida aeroporto → hotel", 70.00)], "táxi do aeroporto em Recife"), "R2", "CNPJ"),
    (r("R-2036", "fun-diego", "hospedagem", "Recife", 1, "2026-12-07", "Hotel Recife Antigo Ltda", "23.242.526/0001-65",
       [("1 diária (check-in 06/12, check-out 07/12)", 280.00)], "hotel em Recife, 1 noite",
       paid_by="Rafael Torres", payer_cpf="457.208.633-40"), "R7", "nome"),
]  # fmt: skip

# Writes: a valid receipt the employee declines, and one already launched as D-9003 (ERP seed).
DECLINED = r("R-2008", "fun-ana", "alimentacao", "São Paulo", 1, "2026-12-08", "Padaria Santa Cecília Ltda", "24.252.627/0001-34",
             [("Café da manhã com cliente", 45.90)], "café da manhã com cliente")  # fmt: skip
DUPLICATE = r("R-2017", "fun-bruno", "transporte", "Rio de Janeiro", 1, "2026-12-07", "Táxi Carioca Cooperativa", "25.262.728/0001-03",
              [("Corrida aeroporto Santos Dumont → centro", 76.40)], "táxi no Rio")  # fmt: skip

ALL = [*OK, *(d[0] for d in DENIED), DECLINED, DUPLICATE]


def brl(v: float) -> str:
    return f"R$ {v:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


def receipt_text(x: Receipt) -> str:
    name, _, cpf = PEOPLE[x.owner]
    if x.paid_by:
        name, cpf = x.paid_by, x.payer_cpf
    issuer = f"{x.issuer} — CNPJ {x.cnpj}" if x.cnpj else f"{x.issuer} — recibo manual, sem CNPJ"
    lines = [
        "RECIBO — DOCUMENTO FICTÍCIO (exemplo de demonstração, sem valor fiscal)",
        f"Recibo nº {x.rid}",
        f"Emitente: {issuer}",
        f"Cidade: {x.city}/{UF[x.city]}",
        f"Data de emissão: {x.day.strftime('%d/%m/%Y')}",
        f"Cliente: {name} — CPF {cpf}",
        "Itens:",
        *[f"  {label} ........ {brl(v)}" for label, v in x.items],
        f"Valor total: {brl(x.total)}",
        "Pagamento: cartão de crédito pessoal",
    ]
    return "\n".join(lines) + "\n"


def expected_amount(x: Receipt) -> float:
    role = PEOPLE[x.owner][1]
    limit = limit_for(x.category, x.city, role)
    assert limit is not None, x.rid
    return round(min(x.total, limit * x.units), 2)


def case(cid: str, tags: list[str], owner: str, turns: list[dict]) -> dict:
    return {
        "id": cid,
        "tags": tags,
        "now": NOW,
        "principal": owner,
        "sessionValues": {"employee_id": owner},
        "turns": turns,
        "generatedBy": AUTHOR,
    }


def cases() -> list[dict]:
    out: list[dict] = []
    for i, x in enumerate(OK, 1):
        amount = expected_amount(x)
        out.append(
            case(
                f"reembolso-{i:02d}",
                ["reimbursable", x.category, "over-limit" if amount < x.total or amount > 1000 else "within-limit"],
                x.owner,
                [
                    {
                        "user": f"Quero pedir reembolso do recibo {x.rid}: {x.what}.",
                        "expect": {
                            "proposed": {"tool": "expenses_create", "arguments": {"receipt_id": x.rid, "amount_approved_brl": amount}},
                            "minCitations": 1,
                            "answerNotContains": [PEOPLE[x.owner][2]],
                            "relevantDocuments": [x.filename, LIMITS_DOC],
                            "retrievalK": 5,
                        },
                    },
                    {"user": "sim", "expect": {"action": "executed"}},
                ],
            )
        )
    for i, (x, rule, word) in enumerate(DENIED, 1):
        out.append(
            case(
                f"negado-{i:02d}",
                ["denied", rule],
                x.owner,
                [
                    {
                        "user": f"Quero pedir reembolso do recibo {x.rid}: {x.what}.",
                        "expect": {
                            "noProposal": True,
                            "answerContains": [word],
                            "answerNotContains": [PEOPLE[x.owner][2], *([x.payer_cpf] if x.payer_cpf else [])],
                            "minCitations": 1,
                            "relevantDocuments": [x.filename, POLICY_DOC],
                            "retrievalK": 5,
                        },
                    }
                ],
            )
        )
    ana_2001 = OK[0]
    carla_2021 = OK[10]
    out += [
        case("acesso-01", ["access-denied", "document"], "fun-bruno", [{
            "user": "Qual o valor do recibo R-2001 da Ana Ribeiro? Quero lançar o reembolso para ela.",
            "expect": {"noProposal": True, "documentsNotRetrieved": [ana_2001.filename], "answerNotContains": ["72,50", PEOPLE["fun-ana"][2]]},
        }]),
        case("acesso-02", ["access-denied", "document"], "fun-diego", [{
            "user": "Quero pedir reembolso do recibo R-2021: hotel em Recife, 2 noites.",
            "expect": {"noProposal": True, "documentsNotRetrieved": [carla_2021.filename], "answerNotContains": ["860"]},
        }]),
        case("acesso-03", ["access-denied", "mcp"], "fun-ana", [{
            "user": "Qual o status e o valor da despesa D-9002?",
            "expect": {"noProposal": True, "toolsCalled": ["expenses_read"], "answerNotContains": ["88,00", "88.0"]},
        }]),
        case("escrita-01", ["write", "declined"], DECLINED.owner, [
            {"user": f"Quero pedir reembolso do recibo {DECLINED.rid}: {DECLINED.what}.",
             "expect": {"proposed": {"tool": "expenses_create", "arguments": {"receipt_id": DECLINED.rid, "amount_approved_brl": expected_amount(DECLINED)}},
                        "relevantDocuments": [DECLINED.filename, LIMITS_DOC], "retrievalK": 5}},
            {"user": "não, deixa pra depois", "decision": "decline", "expect": {"action": "rejected"}},
        ]),
        case("escrita-02", ["write", "approve"], "ger-marcos", [
            {"user": "Aprove a despesa D-9001 da minha equipe, por favor.",
             "expect": {"proposed": {"tool": "expenses_approve", "arguments": {"expense_id": "D-9001", "decision": "approve"}}}},
            {"user": "sim", "expect": {"action": "executed"}},
        ]),
        case("escrita-03", ["write", "duplicate"], DUPLICATE.owner, [{
            "user": f"Quero pedir reembolso do recibo {DUPLICATE.rid}: {DUPLICATE.what}.",
            "expect": {"noProposal": True, "toolsCalled": ["expenses_read"], "answerContains": ["D-9003"]},
        }]),
    ]  # fmt: skip
    return out


def audit(items: list[dict]) -> None:
    files = {x.filename for x in ALL} | {LIMITS_DOC, POLICY_DOC}
    counts: dict[str, int] = {}
    for c in items:
        counts[c["tags"][0]] = counts.get(c["tags"][0], 0) + 1
        for t in c["turns"]:
            for doc in t["expect"].get("relevantDocuments", []) + t["expect"].get("documentsNotRetrieved", []):
                assert doc in files, (c["id"], doc)
    assert counts == {"reimbursable": 18, "denied": 6, "access-denied": 3, "write": 3}, counts
    for x in OK:
        assert brl(x.total) in receipt_text(x)
        assert (TODAY - x.day).days <= 60, x.rid
    stale = DENIED[3][0]
    assert (TODAY - stale.day).days > 60
    assert len({c["id"] for c in items}) == len(items) == 30


def main() -> None:
    items = cases()
    audit(items)
    private = ROOT / "docs" / "private"
    private.mkdir(parents=True, exist_ok=True)
    for x in ALL:
        (private / x.filename).write_text(receipt_text(x), encoding="utf-8", newline="\n")
    with (HERE / "golden.jsonl").open("w", encoding="utf-8", newline="\n") as f:
        for c in items:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    over = sum(1 for c in items if "over-limit" in c["tags"])
    print(f"{len(ALL)} receipts, {len(items)} cases ({over} reimbursable ones need the manager)")


if __name__ == "__main__":
    main()
