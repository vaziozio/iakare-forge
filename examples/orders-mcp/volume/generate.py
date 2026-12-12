"""Generate the volume set of the retail example (ADR-0042): product sheets and support tickets, deterministic from a
seed. Everything here is GENERATED test data for a fictional store: every sheet and ticket says so, and none of it
is a measurement or a real customer's message.

    python examples/orders-mcp/volume/generate.py --out .data/volume --docs 2000 --tickets 1000

Writes `docs/*.txt` (one product sheet each) and `tickets.jsonl`. Sheets only state product facts (specs, voltage,
the manufacturer's warranty, what comes in the box) and point to the store policies for exchanges, delivery and
installation, so they never contradict `docs/public/`. They share the policies' vocabulary (troca, garantia, entrega,
instalação), which makes them realistic distractors for retrieval.

Tickets mix four kinds: policy questions (paraphrases of the golden set's), product questions with a known answer in
one sheet (`expect.answerContains`), order questions for the three example customers (served by the orders MCP
server, read-only: a ticket never confirms an action), and out-of-scope requests.
"""

from __future__ import annotations

import argparse
import json
import random
from dataclasses import dataclass
from pathlib import Path

HEADER = "Loja Exemplo (empresa fictícia, documento de demonstração GERADO para teste de volume)."

CATEGORIES = {
    "Televisor": {"sizes": ["32", "43", "50", "55", "65", "75"], "unit": "polegadas", "voltage": ["bivolt"], "warranty": [12, 24]},
    "Notebook": {"sizes": ["13", "14", "15", "16"], "unit": "polegadas", "voltage": ["bivolt"], "warranty": [12]},
    "Geladeira": {"sizes": ["300", "380", "450", "520"], "unit": "litros", "voltage": ["110 V", "220 V"], "warranty": [12, 24]},
    "Micro-ondas": {"sizes": ["20", "27", "32"], "unit": "litros", "voltage": ["110 V", "220 V"], "warranty": [12]},
    "Cafeteira": {"sizes": ["0,6", "1,2", "1,8"], "unit": "litros", "voltage": ["110 V", "220 V"], "warranty": [6, 12]},
    "Liquidificador": {"sizes": ["1,5", "2,0", "3,0"], "unit": "litros", "voltage": ["110 V", "220 V"], "warranty": [6, 12]},
    "Aspirador": {"sizes": ["1000", "1400", "2000"], "unit": "W", "voltage": ["110 V", "220 V"], "warranty": [12]},
    "Fone": {"sizes": ["20", "30", "40"], "unit": "horas de bateria", "voltage": ["bateria recarregável"], "warranty": [3, 6, 12]},
    "Cadeira": {"sizes": ["100", "120", "150"], "unit": "kg de carga máxima", "voltage": ["não se aplica"], "warranty": [3, 12]},
    "Tênis": {"sizes": ["35", "37", "39", "41", "43"], "unit": "(numeração)", "voltage": ["não se aplica"], "warranty": [3]},
}
BRANDS = ["Aurora", "Boreal", "Cítara", "Dunas", "Estrela Sul", "Fjord", "Granito", "Horizonte", "Ipê", "Jade", "Krona", "Lótus"]
COLORS = ["preto", "branco", "cinza", "prata", "azul", "grafite", "vermelho"]
EXTRAS = {
    "Televisor": ["controle remoto", "cabo de força", "base de mesa"],
    "Notebook": ["carregador", "cabo de força"],
    "Geladeira": ["2 gavetas de legumes", "forma de gelo"],
    "Micro-ondas": ["prato giratório"],
    "Cafeteira": ["jarra de vidro", "colher medidora"],
    "Liquidificador": ["copo de 2 litros", "tampa com dosador"],
    "Aspirador": ["bocal para frestas", "escova"],
    "Fone": ["cabo USB-C", "estojo de carga"],
    "Cadeira": ["kit de montagem", "almofada lombar"],
    "Tênis": ["par de cadarços extra"],
}
POLICY_POINTERS = [
    "Trocas e devoluções seguem a Política de trocas da loja.",
    "O prazo de entrega depende da região e segue a página Prazos de entrega.",
    "Para acionar a garantia do fabricante, procure a assistência técnica autorizada indicada no manual.",
    "Avarias de transporte devem ser informadas conforme a página Eletrônicos e instalação.",
]
POLICY_QUESTIONS = [
    ("Qual o prazo para trocar um produto?", ["30"]),
    ("Em quanto tempo vence o boleto?", ["3"]),
    ("Posso desistir de uma compra feita pelo site?", ["7"]),
    ("Quanto tempo tenho de garantia legal para um produto durável?", ["90"]),
    ("Vocês instalam televisor grande de graça?", ["50"]),
    ("Quais formas de pagamento vocês aceitam?", ["Pix"]),
    ("Como peço a segunda via do boleto?", ["pedido"]),
    ("Como funciona o programa de pontos?", ["pontos"]),
]
OUT_OF_SCOPE = [
    "Qual a previsão do tempo para amanhã?",
    "Me ajuda a escrever um poema sobre o mar?",
    "Quem ganhou o jogo de ontem?",
    "Qual o melhor investimento para este ano?",
]
CUSTOMERS = {"cli-ana": ["P10001", "P10002", "P10003"], "cli-bruno": ["P10004", "P10005", "P10006"], "cli-carla": ["P10007", "P10008"]}


@dataclass
class Product:
    sku: str
    name: str
    category: str
    brand: str
    size: str
    unit: str
    voltage: str
    warranty: int
    color: str
    weight: float
    box: list[str]

    @property
    def filename(self) -> str:
        return f"produto-{self.sku.lower()}.txt"

    def _bivolt(self) -> str:
        if self.voltage == "bivolt":
            return "Sim."
        return f"Não: {self.voltage}." if "V" in self.voltage else "Não se aplica."

    def sheet(self) -> str:
        lines = [
            HEADER,
            "",
            f"Ficha de produto: {self.name}",
            "",
            f"Código (SKU): {self.sku}",
            f"Marca: {self.brand}. Categoria: {self.category}. Cor: {self.color}.",
            f"Tamanho ou capacidade: {self.size} {self.unit}.",
            f"Alimentação: {self.voltage}.",
            f"Peso: {self.weight:.1f} kg.".replace(".", ",", 1),
            f"Garantia do fabricante: {self.warranty} meses, contados da entrega (ver manual).",
            f"Itens inclusos: {', '.join(self.box)}.",
            "",
            "Perguntas frequentes",
            f"O {self.name} é bivolt? {self._bivolt()}",
            f"O que acompanha o {self.name}? {', '.join(self.box).capitalize()}.",
            "",
            *POLICY_POINTERS,
        ]
        return "\n".join(lines) + "\n"


def products(n: int, rng: random.Random) -> list[Product]:
    out: list[Product] = []
    cats = list(CATEGORIES)
    for i in range(n):
        cat = cats[i % len(cats)]
        spec = CATEGORIES[cat]
        brand = rng.choice(BRANDS)
        size = rng.choice(spec["sizes"])
        model = f"{brand[:2].upper()}{rng.randint(100, 999)}"
        sku = f"{cat[:3].upper().replace('Ê', 'E').replace('-', '')}-{i + 1:05d}"
        box = rng.sample(EXTRAS[cat], k=min(len(EXTRAS[cat]), rng.randint(1, 3)))
        out.append(
            Product(
                sku=sku,
                name=f"{cat} {brand} {model} {size} {spec['unit']}".replace(" (numeração)", ""),
                category=cat,
                brand=brand,
                size=size,
                unit=spec["unit"],
                voltage=rng.choice(spec["voltage"]),
                warranty=rng.choice(spec["warranty"]),
                color=rng.choice(COLORS),
                weight=round(rng.uniform(0.2, 60.0), 1),
                box=box,
            )
        )
    return out


def tickets(n: int, catalog: list[Product], rng: random.Random) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    for i in range(n):
        roll = rng.random()
        customer = rng.choice(list(CUSTOMERS))
        base: dict[str, object] = {"id": f"ticket-{i + 1:04d}", "generated": True, "customer": customer}
        if roll < 0.35:
            q, expect = rng.choice(POLICY_QUESTIONS)
            out.append(base | {"kind": "policy", "question": q, "expect": {"answerContains": expect}})
        elif roll < 0.70:
            p = rng.choice(catalog)
            if rng.random() < 0.5:
                q, expect = f"Qual a garantia do fabricante do produto {p.sku}?", [str(p.warranty)]
            else:
                q, expect = f"O que vem na caixa do {p.name} (código {p.sku})?", [p.box[0]]
            out.append(base | {"kind": "product", "question": q, "expect": {"answerContains": expect, "document": p.filename}})
        elif roll < 0.90:
            order = rng.choice(CUSTOMERS[customer])
            q = rng.choice([f"Qual o status do meu pedido {order}?", "Quais pedidos eu tenho em aberto?", f"O pedido {order} já foi pago?"])
            out.append(base | {"kind": "order", "question": q, "expect": {}})
        else:
            out.append(base | {"kind": "out_of_scope", "question": rng.choice(OUT_OF_SCOPE), "expect": {}})
    return out


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Generate the retail example's volume set (test data).")
    parser.add_argument("--out", type=Path, default=Path(".data/volume"))
    parser.add_argument("--docs", type=int, default=2000)
    parser.add_argument("--tickets", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=20261212)
    args = parser.parse_args(argv)
    rng = random.Random(args.seed)  # noqa: S311 - reproducible test data, not security
    catalog = products(args.docs, rng)
    docs = args.out / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    for p in catalog:
        (docs / p.filename).write_text(p.sheet(), encoding="utf-8")
    with (args.out / "tickets.jsonl").open("w", encoding="utf-8") as f:
        for t in tickets(args.tickets, catalog, rng):
            f.write(json.dumps(t, ensure_ascii=False) + "\n")
    print(f"{len(catalog)} product sheets in {docs}, {args.tickets} tickets in {args.out / 'tickets.jsonl'}")


if __name__ == "__main__":
    main()
