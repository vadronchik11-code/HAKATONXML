from __future__ import annotations

import argparse
import base64
import io
import random
import uuid
import zipfile
from xml.sax.saxutils import escape

TOWNS = ["Кыштым", "Миасс", "Карабаш", "Златоуст", "Сатка", "Касли", "Аша", "Куса", "Верхний Уфалей",
         "Чебаркуль", "Пласт", "Троицк", "Еманжелинск", "Коркино", "Копейск", "Нязепетровск"]
SUBST = ["Северная", "Южная", "Заводская", "Тополиная", "Солнечная", "Горная", "Озёрная", "Лесная",
         "Полевая", "Речная", "Садовая", "Центральная", "Восточная", "Западная", "Шершни", "Смолино",
         "Металлург", "Синеглазово", "Исеть", "Уральская", "Береговая", "Тургояк", "Ильменская",
         "Сосновская", "Красноармейская", "Первомайская", "Октябрьская", "Шагол", "Новоградская"]
STREETS = ["Ленина", "Карла Маркса", "Свободы", "Мира", "Победы", "Гагарина", "Кирова", "Советская",
           "Пушкина", "Труда", "Молодёжная", "Школьная", "Набережная", "Цвиллинга", "Энтузиастов"]
SURN = ["Кузнецов", "Смирнов", "Попов", "Васильев", "Новиков", "Морозов", "Волков", "Лебедев",
        "Соловьёв", "Зайцев", "Павлов", "Семёнов", "Голубев", "Виноградов", "Богданов", "Шевченко",
        "Тарасов", "Белов", "Комаров", "Орлов", "Киселёв", "Макаров", "Андреев", "Ковалёв", "Ильин",
        "Гусев", "Титов", "Кудрявцев", "Баранов", "Куликов", "Беляев", "Медведев", "Антонов"]
MALE = ["Иван", "Сергей", "Андрей", "Алексей", "Дмитрий", "Николай", "Владимир", "Олег", "Юрий", "Павел"]
FEMALE = ["Анна", "Ольга", "Татьяна", "Елена", "Наталья", "Ирина", "Светлана", "Мария", "Юлия"]
PATR = ["Иванович", "Сергеевич", "Петрович", "Николаевич", "Александрович", "Юрьевич", "Викторович"]
ORGS = ["Ромашка", "Уралсталь", "Север-Строй", "Тепломаш", "Агрокомплекс", "Магнит-Урал", "Строймонтаж",
        "Кыштымский медеэлектролитный завод", "Челябэнергосбыт", "Горводоканал"]
NS = ('<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" '
      'xmlns:cim="http://iec.ch/TC57/2013/CIM-schema-cim16#" xmlns:me="http://monitel.com/2014/schema-cim16#">')
KIND = "http://iec.ch/TC57/2013/CIM-schema-cim16#CustomerKind."

def fio(r: random.Random) -> tuple[str, str, str, bool]:
    female = r.random() < 0.5
    s = r.choice(SURN)
    if female:
        s = s + "а" if s.endswith(("ов", "ёв", "ев", "ин")) else s
        return s, r.choice(FEMALE), r.choice(PATR)[:-2] + "на", True
    return s, r.choice(MALE), r.choice(PATR), False

def inn10(r: random.Random) -> str:
    d = "74" + "".join(str(r.randint(0, 9)) for _ in range(7))
    w = (2, 4, 10, 3, 5, 9, 4, 6, 8)
    return d + str(sum(int(a) * b for a, b in zip(d, w)) % 11 % 10)

def docx_bytes(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types/>')
        z.writestr("word/document.xml",
                   '<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="w"><w:body><w:p><w:r><w:t>'
                   + escape(text) + "</w:t></w:r></w:p></w:body></w:document>")
    return buf.getvalue()

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=")

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("output")
    ap.add_argument("--tp", type=int, default=300, help="количество ТП (масштаб модели)")
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    r = random.Random(a.seed)
    uid = lambda: "_" + str(uuid.UUID(int=r.getrandbits(128), version=4))
    out = open(a.output, "w", encoding="utf-8")
    w = out.write
    w('<?xml version="1.0" encoding="utf-8"?>\n' + NS + "\n")
    w("  <!-- Выгрузка ПК «СК-11», ответственный Петров Сергей Иванович, тел. 8 (351) 234-56-78 -->\n")

    def obj(cls: str, oid: str, props: list[tuple[str, str]], refs: list[tuple[str, str]] = ()) -> None:
        w(f'  <cim:{cls} rdf:about="#{oid}">\n')
        w(f"    <cim:IdentifiedObject.mRID>{oid[1:]}</cim:IdentifiedObject.mRID>\n")
        for k, v in props:
            if k.startswith("<"):
                w("    " + k + "\n")
            else:
                w(f"    <{k}>{escape(v)}</{k}>\n")
        for k, t in refs:
            w(f'    <{k} rdf:resource="{t}"/>\n')
        w(f"  </cim:{cls}>\n")

    bv = {}
    for kv in (110, 35, 10, 6, 0.4):
        bv[kv] = uid()
        obj("BaseVoltage", bv[kv], [("cim:IdentifiedObject.name", f"{kv} кВ"), ("cim:BaseVoltage.nominalVoltage", str(kv))])
    nt = uid()
    obj("NameType", nt, [("cim:IdentifiedObject.name", "Диспетчерское наименование")])
    region = uid()
    obj("GeographicalRegion", region, [("cim:IdentifiedObject.name", "Челябинская область")])
    res_ids = []
    for t in TOWNS[:6]:
        rid = uid()
        res_ids.append(rid)
        adj = t + ("ский" if not t.endswith(("а", "ь")) else "")
        obj("SubGeographicalRegion", rid, [("cim:IdentifiedObject.name", f"{adj} РЭС")], [("cim:SubGeographicalRegion.Region", "#" + region)])

    feeders = []
    n_ps = max(3, a.tp // 60)
    used_ps = set()
    for i in range(n_ps):
        sid = uid()
        name = r.choice(SUBST)
        while name in used_ps and len(used_ps) < len(SUBST):
            name = r.choice(SUBST)
        if name in used_ps:
            name = f"{name}-{i}"
        used_ps.add(name)
        kv = r.choice((110, 35))
        obj("Substation", sid, [("cim:IdentifiedObject.name", f"ПС {kv} кВ {name}"),
                                ("cim:IdentifiedObject.description", f"Подстанция {name}, г. {r.choice(TOWNS)}, ввод 1987"),
                                ("me:IdentifiedObject.inventoryNumber", str(r.randint(10 ** 7, 10 ** 8 - 1)))],
            [("cim:Substation.Region", "#" + r.choice(res_ids)),
             ("cim:PowerSystemResource.Location", "#" + (loc := uid()))])
        obj("Location", loc, [("cim:IdentifiedObject.name", f"Площадка ПС {name}")])
        obj("PositionPoint", uid(), [("cim:PositionPoint.xPosition", f"{60 + r.random():.6f}"),
                                     ("cim:PositionPoint.yPosition", f"{55 + r.random():.6f}")],
            [("cim:PositionPoint.Location", "#" + loc)])
        nm = uid()
        obj("Name", nm, [("cim:Name.name", f"ПС {name}")], [("cim:Name.NameType", "#" + nt), ("cim:Name.IdentifiedObject", "#" + sid)])
        for tnum in (1, 2):
            obj("PowerTransformer", uid(), [("cim:IdentifiedObject.name", f"Т-{tnum}"),
                                            ("cim:Equipment.normallyInService", "true"),
                                            ("cim:Asset.serialNumber", str(r.randint(100000, 999999)))],
                [("cim:Equipment.EquipmentContainer", "#" + sid)])
        for fnum in range(1, r.randint(3, 6)):
            fid = uid()
            feeders.append((fid, name, fnum))
            obj("Feeder", fid, [("cim:IdentifiedObject.name", f"ВЛ-10 кВ ф.{fnum + 10 * i} ПС {name}")],
                [("cim:Feeder.NormalEnergizingSubstation", "#" + sid)])
            obj("ACLineSegment", uid(), [("cim:IdentifiedObject.name", f"ВЛ 10 кВ {name} - отпайка {fnum}"),
                                         ("cim:Conductor.length", f"{r.uniform(0.5, 25):.3f}"),
                                         ("cim:ACLineSegment.r", f"{r.uniform(0.1, 0.9):.4f}")],
                [("cim:ConductingEquipment.BaseVoltage", "#" + bv[10]), ("cim:Equipment.EquipmentContainer", "#" + fid)])

    tp_numbers = r.sample(range(100, max(9999, a.tp * 3)), a.tp)
    customers = 0
    for k, tpn in enumerate(tp_numbers):
        fid, psname, fnum = r.choice(feeders)
        tid = uid()
        typ = r.choice(("ТП", "КТП", "КТПН", "РП")) if k % 25 else "РП"
        obj("Substation", tid, [("cim:IdentifiedObject.name", f"{typ}-{tpn}"),
                                ("cim:IdentifiedObject.aliasName", f"{typ} {tpn} {r.choice(STREETS)}"),
                                ("me:Substation.inventoryNumber", f"ИНВ-{r.randint(10 ** 5, 10 ** 6 - 1)}")],
            [("cim:Substation.Region", "#" + r.choice(res_ids)), ("me:Substation.Feeder", "#" + fid)])
        obj("PowerTransformer", uid(), [("cim:IdentifiedObject.name", "Т-1"),
                                        ("cim:PowerTransformer.ratedS", str(r.choice((100, 160, 250, 400, 630))))],
            [("cim:Equipment.EquipmentContainer", "#" + tid)])
        an = uid()
        obj("Analog", an, [("cim:IdentifiedObject.name", f"P {typ}-{tpn}"), ("cim:Analog.normalValue", f"{r.uniform(10, 400):.2f}"),
                           ("cim:Measurement.measurementType", "ThreePhaseActivePower")],
            [("cim:Measurement.PowerSystemResource", "#" + tid)])
        for _ in range(r.randint(1, 4)):
            customers += 1
            cid = uid()
            street, house, flat = r.choice(STREETS), r.randint(1, 120), r.randint(1, 200)
            town = r.choice(TOWNS)
            if r.random() < 0.75:
                s, f, p, fem = fio(r)
                full = f"{s} {f} {p}"
                kind = "residential"
                extra = [("cim:Customer.specialNeed", f"Многодетная семья, паспорт 75 0{r.randint(1, 9)} {r.randint(100000, 999999)}"),
                         ("me:Customer.passport", f"75 1{r.randint(0, 9)} {r.randint(100000, 999999)}"),
                         ("me:Customer.snils", f"{r.randint(100, 999)}-{r.randint(100, 999)}-{r.randint(100, 999)} {r.randint(10, 99)}")]
                email = f"{s.lower()}.{f[0].lower()}@mail.ru".replace("ё", "e")
                email = "".join(c for c in email if c.isascii()) or "user@mail.ru"
                email = f"user{r.randint(1, 99999)}@mail.ru" if email.startswith("@") else email
            else:
                org = r.choice(ORGS)
                full = f'ООО «{org}»' if r.random() < 0.7 else f"ИП {r.choice(SURN)} {r.choice(MALE)} {r.choice(PATR)}"
                kind = "commercialIndustrial"
                extra = [("me:Organisation.INN", inn10(r)), ("me:Organisation.KPP", "7451" + str(r.randint(10000, 99999)))]
                email = f"info{r.randint(1, 999)}@{r.choice(['chelenergo.ru', 'uralsteel.ru', 'romashka74.ru'])}"
            w(f'  <cim:Customer rdf:about="#{cid}">\n')
            w(f"    <cim:IdentifiedObject.mRID>{cid[1:]}</cim:IdentifiedObject.mRID>\n")
            w(f"    <cim:IdentifiedObject.name>{escape(full)}</cim:IdentifiedObject.name>\n")
            w(f'    <cim:Customer.kind rdf:resource="{KIND}{kind}"/>\n')
            for kk, vv in extra:
                w(f"    <{kk}>{escape(vv)}</{kk}>\n")
            w("    <cim:Customer.mainAddress>\n      <cim:StreetAddress>\n        <cim:StreetAddress.streetDetail>\n"
              f"          <cim:StreetDetail><cim:StreetDetail.type>ул.</cim:StreetDetail.type>"
              f"<cim:StreetDetail.name>{street}</cim:StreetDetail.name><cim:StreetDetail.number>{house}</cim:StreetDetail.number>"
              f"<cim:StreetDetail.suiteNumber>{flat}</cim:StreetDetail.suiteNumber></cim:StreetDetail>\n"
              "        </cim:StreetAddress.streetDetail>\n        <cim:StreetAddress.townDetail>\n"
              f"          <cim:TownDetail><cim:TownDetail.name>{town}</cim:TownDetail.name>"
              f"<cim:TownDetail.code>456{r.randint(100, 999)}</cim:TownDetail.code></cim:TownDetail>\n"
              "        </cim:StreetAddress.townDetail>\n      </cim:StreetAddress>\n    </cim:Customer.mainAddress>\n")
            w(f"    <cim:Customer.phone1>\n      <cim:TelephoneNumber><cim:TelephoneNumber.localNumber>+7 (9{r.randint(10, 99)}) "
              f"{r.randint(100, 999)}-{r.randint(10, 99)}-{r.randint(10, 99)}</cim:TelephoneNumber.localNumber></cim:TelephoneNumber>\n"
              "    </cim:Customer.phone1>\n")
            w(f"    <cim:Customer.electronicAddress>\n      <cim:ElectronicAddress><cim:ElectronicAddress.email1>{email}"
              "</cim:ElectronicAddress.email1></cim:ElectronicAddress>\n    </cim:Customer.electronicAddress>\n")
            w(f"    <me:Customer.accountNumber>{r.randint(10 ** 9, 10 ** 10 - 1)}</me:Customer.accountNumber>\n")
            w(f"    <me:Customer.annualConsumption>{r.randint(500, 200000)}</me:Customer.annualConsumption>\n")
            w(f'    <me:Customer.TP rdf:resource="#{tid}"/>\n')
            if r.random() < 0.1:
                txt = f"Акт осмотра {typ}-{tpn}. Абонент {full}, ул. {street}, д. {house}. Тел. 8-912-{r.randint(100, 999)}-{r.randint(10, 99)}-{r.randint(10, 99)}"
                data = docx_bytes(txt) if r.random() < 0.5 else txt.encode("utf-8")
                w(f'    <me:Customer.attachment rdf:datatype="http://www.w3.org/2001/XMLSchema#base64Binary">'
                  f"{base64.b64encode(data).decode()}</me:Customer.attachment>\n")
            if r.random() < 0.05:
                w(f'    <me:Customer.photo rdf:datatype="http://www.w3.org/2001/XMLSchema#base64Binary">{base64.b64encode(PNG).decode()}</me:Customer.photo>\n')
            if r.random() < 0.2:
                w(f'    <me:Customer.document rdf:resource="https://portal.chelenergo.ru/docs/{typ}-{tpn}/dogovor_{tpn}.pdf"/>\n')
            w("  </cim:Customer>\n")
        if k % 10 == 0:
            s, f, p, fem = fio(r)
            eid = uid()
            obj("Employee" if k % 20 else "Person", eid,
                [("cim:IdentifiedObject.name", f"{s} {f[0]}.{p[0]}."), ("cim:Person.lastName", s),
                 ("cim:Person.firstName", f), ("cim:Person.mName", p),
                 ("me:Employee.personnelNumber", str(r.randint(10000, 99999))),
                 ("me:Employee.position", "Мастер участка"),
                 ("cim:IdentifiedObject.description",
                  f"Закреплён за {typ}-{tpn}, ПС {psname}. Моб. +7 912 {r.randint(100, 999)} {r.randint(10, 99)} {r.randint(10, 99)}, "
                  f"ИНН {inn10(r)}0{r.randint(0, 9)}, e-mail {s.lower()[:3]}@chelenergo.ru".replace("ё", "е"))],
                [("me:Employee.Substation", "#" + tid)])
        if k % 50 == 0:
            w(f"  <!-- ремонт {typ}-{tpn} выполнил {r.choice(SURN)} {r.choice(MALE)[0]}.{r.choice(MALE)[0]}. -->\n")
    w("</rdf:RDF>\n")
    out.close()
    print(f"Создано: ТП/РП {a.tp}, ПС {n_ps}, фидеров {len(feeders)}, абонентов {customers}")

if __name__ == "__main__":
    main()
