import numpy as np
import pandas as pd

SLICE_DATE = pd.Timestamp("2026-07-01 00:00", tz="Etc/GMT-3")
STAGE_ROLE = {"Проверка заявки": "specialist", "Согласование руководителем": "manager",
              "Согласование бюджета": "finance", "Проверка договора": "legal",
              "Исполнение заявки": "procurement", "Доработка заявки": "requester",
              "Внеплановая проверка": "auditor"}
TYPE_RU = {"standard": "обычная", "urgent": "срочная", "contract": "договорная"}


def load_jobs(path):
    log = pd.read_csv(path, encoding="utf-8-sig")
    log["time"] = pd.to_datetime(log.Timestamp, utc=True).dt.tz_convert("Etc/GMT-3")
    opened = log[log.EventType == "task_created"].set_index("TaskId")
    closed = log[log.EventType == "task_completed"].set_index("TaskId")
    jobs = opened[["ProcessInstanceId", "ActivityName", "RequestType", "EventIndex", "time"]].join(
        closed[["time", "Role", "UserId", "Result"]].rename(columns={"time": "closed"}))
    jobs["seconds"] = (jobs.closed - jobs.time).dt.total_seconds()
    jobs["hours"] = [business_hours(a, b) for a, b in zip(jobs.time, jobs.closed)]
    return jobs.sort_values(["ProcessInstanceId", "EventIndex"])


def business_hours(start, stop):
    if pd.isna(stop):
        return np.nan
    seconds = 0.0
    for day in pd.date_range(start.normalize(), stop.normalize()):
        if day.dayofweek < 5:
            a = max(start, day + pd.Timedelta(hours=9))
            b = min(stop, day + pd.Timedelta(hours=18))
            seconds += max((b - a).total_seconds(), 0)
    return seconds / 3600


def stamp(t):
    return t.strftime("%d.%m %H:%M:%S")


def card(fact, reason):
    return f"Факт: {fact}. Почему отмечено: {reason}."


def route_rules(pid, p):
    names = list(p.ActivityName)
    pos = {n: i for i, n in reversed(list(enumerate(names)))}
    budget, boss, buy = "Согласование бюджета", "Согласование руководителем", "Исполнение заявки"
    if budget in pos and boss not in pos:
        yield ("Нет решения руководителя",
               card(f"бюджет запрошен {stamp(p.time.iloc[pos[budget]])}, задания руководителю в заявке нет",
                    "обязательный этап обойдён"))
    if buy in pos and budget in pos and pos[buy] < pos[budget]:
        yield ("Закупка раньше бюджета",
               card(f"исполнение закрыто {stamp(p.closed.iloc[pos[buy]])}, бюджет запрошен только "
                    f"{stamp(p.time.iloc[pos[budget]])}", "деньги подтверждались после закупки"))
    main = p[p.ActivityName != "Внеплановая проверка"]
    for (_, a), (_, b) in zip(main.iloc[:-1].iterrows(), main.iloc[1:].iterrows()):
        if a.ActivityName == b.ActivityName == "Проверка заявки":
            yield ("Дублирующая проверка",
                   card(f"проверка заявки создана дважды: {stamp(a.time)} и {stamp(b.time)}",
                        "между ними нет возврата и доработки"))


def people_rules(pid, p):
    for r in p.dropna(subset=["Role"]).itertuples():
        if r.Role != STAGE_ROLE[r.ActivityName]:
            yield ("Чужая роль на этапе",
                   card(f"этап «{r.ActivityName}» закрыт {stamp(r.closed)} с ролью {r.Role} "
                        f"(решение {r.Result})", f"этап должна закрывать роль {STAGE_ROLE[r.ActivityName]}"))


def time_rules(pid, p, typical):
    for r in p[(p.ActivityName == "Проверка заявки") & (p.hours >= 4)].itertuples():
        base = typical[(r.ActivityName, r.RequestType)]
        yield ("Затянутая проверка",
               card(f"{r.hours:.0f} раб. ч, с {stamp(r.time)} по {stamp(r.closed)}",
                    f"обычно для этого типа ({TYPE_RU[r.RequestType]}) {base * 60:.0f} мин"))
    quick = p[p.seconds < 60]
    if len(quick):
        parts = "; ".join(f"{r.ActivityName} за {r.seconds:.0f} с" for r in quick.itertuples())
        yield ("Формальное закрытие", card(parts, "за такое время заявку вряд ли можно изучить"))
    for r in p[p.closed.isna()].itertuples():
        if business_hours(r.time, SLICE_DATE) > 45:
            yield ("Брошенное задание",
                   card(f"«{r.ActivityName}» открыто с {stamp(r.time)}, на 01.07.2026 прошло "
                        f"{(SLICE_DATE - r.time).days} дн.", "это больше пяти рабочих дней"))


def extra_rules(pid, p):
    returns = int((p.Result == "return").sum())
    if returns >= 3:
        yield ("Цикл возвратов",
               card(f"решение «вернуть» принято {returns} раз", "у большинства заявок возвратов нет, "
                    "допустимый повтор встречается один раз"))
    audit = p[p.ActivityName == "Внеплановая проверка"]
    if len(audit):
        yield ("Аудит вне маршрута (проверить вручную)",
               card("задания аудитора созданы " + " и ".join(stamp(t) for t in audit.time),
                    "этапа нет в маршруте, причина не записана; нарушение не доказано"))


def main():
    jobs = load_jobs("students.csv")
    typical = jobs.groupby(["ActivityName", "RequestType"]).hours.median()
    found = []
    for pid, p in jobs.groupby("ProcessInstanceId"):
        for rule in (route_rules(pid, p), people_rules(pid, p), time_rules(pid, p, typical), extra_rules(pid, p)):
            found += [(pid, kind, text) for kind, text in rule]
    result = pd.DataFrame(found, columns=["ProcessInstanceId", "AnomalyType", "Explanation"]).drop_duplicates()
    result.to_csv("anomalies.csv", index=False, encoding="utf-8-sig")
    print(len(result), result.ProcessInstanceId.nunique())
    print(result.AnomalyType.value_counts().to_string())


if __name__ == "__main__":
    main()
