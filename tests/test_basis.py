"""M7 制度条款关联层测试：装载（任务 11）/ 召回（任务 38）/ 输出（任务 39）。"""

from __future__ import annotations

import pytest

from minutes_supervision.basis.clauses import (
    ASSOCIATION_NOTE,
    DOC_NUMBER,
    OUTCOME_GUARD_SOURCE,
    STRENGTH_STRONG,
    ClauseAssociation,
    ClauseSourceError,
    OutcomeTermError,
    all_clauses,
    assert_clauses_verbatim,
    assert_no_outcome,
    clause_by_id,
    find_source_txt,
    load_source_text,
    verify_clauses_verbatim,
)
from minutes_supervision.basis.topics import RecallResult, recall_clauses


# ---------------------------------------------------------------------------
# 装载部分（任务 11）：条款条数非零 / 原文逐字一致 / 任一条可回指源文件
# ---------------------------------------------------------------------------


def test_clause_table_non_empty_and_shape():
    clauses = all_clauses()
    assert len(clauses) > 0
    assert len({clause.clause_id for clause in clauses}) == len(clauses)
    for clause in clauses:
        assert clause.doc_number == DOC_NUMBER
        assert clause.item_no and clause.sub_no and clause.text
    assert clause_by_id("core18-08-04") is not None


def test_all_clause_texts_verbatim_against_source():
    source = load_source_text()
    if source is None:
        pytest.skip("语料 txt 不可达，跳过源文件逐字核对")
    assert verify_clauses_verbatim(source) == ()
    assert_clauses_verbatim(source)  # 源文件存在时必须真跑，不抛错


def test_self_check_rejects_mismatch_with_explicit_code():
    with pytest.raises(ClauseSourceError) as exc:
        assert_clauses_verbatim("这里只是空话，没有任何制度条款原文。")
    assert "条款与原文不符" in str(exc.value)
    assert exc.value.code == "E_BASIS_CLAUSE_TEXT_MISMATCH"
    assert len(exc.value.mismatched) == len(all_clauses())


def test_any_clause_points_back_to_source_file():
    path = find_source_txt()
    if path is None:
        pytest.skip("语料 txt 不可达，跳过源文件回指")
    source = path.read_text(encoding="utf-8")
    clause = all_clauses()[0]
    assert clause.text in source
    assert clause.item_title in source
    assert clause.source_file.endswith(".html")


# ---------------------------------------------------------------------------
# 召回部分（任务 38）：主题命中 / 相似主题误命中 / 无关联条款
# ---------------------------------------------------------------------------


def test_recall_topic_hit():
    result = recall_clauses("值班表应当在全院公开，值班人员资质和人数要明确")
    assert "值班" in result.topics
    assert "core18-05-03" in result.clause_ids
    assert result.note == ASSOCIATION_NOTE
    assert result.scores  # 输出一组候选，附三因素评分
    assert all(score.hit_count >= 1 for score in result.scores)


def test_recall_similar_topic_not_misrouted():
    # 术前讨论 ≠ 死亡病例讨论 / 疑难病例讨论，相似「讨论」主题不得串台
    result = recall_clauses("术前讨论的结论应当记入病历，术者必须参加")
    assert "core18-08-04" in result.clause_ids
    assert "core18-09-01" not in result.clause_ids
    assert "core18-06-03" not in result.clause_ids
    assert "core18-15-02" not in result.clause_ids

    # 「病例讨论」是「死亡病例讨论」的子串，长词优先防误命中
    death = recall_clauses("死亡病例讨论原则上应当在患者死亡1周内完成")
    assert death.clause_ids == ["core18-09-01"]
    assert "core18-06-03" not in death.clause_ids


def test_recall_no_association():
    result = recall_clauses("今天食堂菜单公布了，下午两点开会")
    assert result.topics == []
    assert result.clause_ids == []
    assert result.associations == []
    assert result.note == ASSOCIATION_NOTE


def test_recall_ranking_three_factors():
    # 命中条数 + 主题标签匹配度
    multi = recall_clauses(
        "死亡病例讨论原则上应当在患者死亡1周内完成。尸检病例在尸检报告出具后1周内必须再次讨论。"
    )
    top = multi.scores[0]
    assert top.clause_id == "core18-09-01"
    assert top.hit_count == 2
    assert top.topic_match == 1

    keyword_only = recall_clauses("疑难病例均应由科室组织开展讨论")
    tag_hit = recall_clauses("疑难病例讨论记录的格式和模板")
    assert keyword_only.scores[0].topic_match == 0
    assert tag_hit.scores[0].topic_match == 1

    # 条款层级（项号）：同为标签命中的主题按项号升序（五 → 七 → 八）
    mixed = recall_clauses("值班 抢救 术前讨论")
    first_orders: list[int] = []
    seen: set[str] = set()
    for score in mixed.scores:
        item = score.clause_id.split("-")[1]
        if item not in seen:
            seen.add(item)
            first_orders.append(score.item_order)
    assert first_orders == [5, 7, 8]


# ---------------------------------------------------------------------------
# 输出部分（任务 39）：主题命中 / 相似主题误命中 / 无关联条款 / 原文逐字一致
# ---------------------------------------------------------------------------


def test_association_topic_hit_and_forced_note():
    result = recall_clauses("值班表应当在全院公开")
    assert result.associations
    assoc = result.associations[0]
    assert assoc.clause_id == "core18-05-03"
    assert assoc.doc_number == DOC_NUMBER
    assert assoc.item_no == "五"
    assert assoc.sub_no == "3"
    assert assoc.text_excerpt == clause_by_id("core18-05-03").text
    assert assoc.strength == STRENGTH_STRONG
    assert assoc.note == ASSOCIATION_NOTE
    assert result.to_dict()["note"] == ASSOCIATION_NOTE


def test_association_similar_topic_not_misrouted():
    result = recall_clauses("术前讨论的结论应当记入病历，术者必须参加")
    ids = [assoc.clause_id for assoc in result.associations]
    assert "core18-08-04" in ids
    assert "core18-09-01" not in ids
    assert "core18-06-03" not in ids
    assert all(assoc.note == ASSOCIATION_NOTE for assoc in result.associations)


def test_association_no_clause_yields_empty_output():
    result = recall_clauses("今天食堂菜单公布了")
    assert result.associations == []
    assert result.clause_ids == []
    assert result.note == ASSOCIATION_NOTE  # 无候选也不丢标注语


def test_association_text_excerpt_verbatim():
    path = find_source_txt()
    if path is None:
        pytest.skip("语料 txt 不可达，跳过原文逐字核对")
    source = path.read_text(encoding="utf-8")
    result = recall_clauses("交接班内容应当专册记录，并由交班人员和接班人员共同签字确认")
    assert result.associations
    for assoc in result.associations:
        clause = clause_by_id(assoc.clause_id)
        assert clause is not None
        assert assoc.text_excerpt in clause.text  # 摘录是原文逐字子串
        assert clause.text in source
    keys = set(result.associations[0].to_dict())
    assert {
        "clause_id",
        "doc_number",
        "item_no",
        "sub_no",
        "text_excerpt",
        "strength",
        "note",
    } <= keys


def test_note_cannot_be_omitted_or_overridden():
    with pytest.raises(TypeError):
        RecallResult(note="我自己写的标注")  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        ClauseAssociation(
            clause_id="x",
            doc_number="y",
            item_no="五",
            sub_no="1",
            text_excerpt="原文",
            strength=STRENGTH_STRONG,
            note="我自己写的标注",  # type: ignore[call-arg]
        )


def test_outcome_terms_blocked_with_explicit_code():
    for word in ("合规", "违规", "已完成", "责任判定", "符合要求", "不达标"):
        with pytest.raises(OutcomeTermError) as exc:
            assert_no_outcome(f"本事项{word}")
        assert exc.value.code == "E_BASIS_OUTCOME_TERM"
    with pytest.raises(OutcomeTermError):
        ClauseAssociation("x", "y", "五", "1", "本事项已完成", STRENGTH_STRONG)
    # 条款原文里的「结论」是业务名词，不是合规结论，守卫不得误伤
    assert_no_outcome(clause_by_id("core18-08-04").text)


def test_outcome_guard_source_documented():
    assert "rules.outcome_guard" in OUTCOME_GUARD_SOURCE or "本地等价守卫" in OUTCOME_GUARD_SOURCE
