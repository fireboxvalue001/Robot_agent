"""Finite model choices. All displayed text and parameter links are server-owned."""
import re

from pydantic import Field, ValidationError

from ..planner.types import StrictModel
from .checks import capability_inventory, phase_user_parameters
from .contracts import AgentResponse, MAX_DOCUMENT_STEPS
from .knowledge import assigned_rules
from . import decomposition, document_order, document_audit


MAX_ISSUE_IDS = 1000  # Same upper bound as workflow nodes and report findings.


class Selection(StrictModel):
    question_id: str = Field(min_length=1, max_length=100)
    choice_id: str = Field(min_length=1, max_length=30)
    issue_ids: list[str] = Field(default_factory=list, max_length=MAX_ISSUE_IDS)


class ViewSelection(StrictModel):
    phase_id: str = Field(min_length=1, max_length=100)
    title_choice: str = Field(min_length=1, max_length=30)
    subtitle_choice: str = Field(min_length=1, max_length=30)


class DecisionOutput(StrictModel):
    decisions: list[Selection] = Field(min_length=1, max_length=1000)
    views: list[ViewSelection] = Field(default_factory=list, max_length=MAX_DOCUMENT_STEPS)


class ReportAssemblyError(ValueError):
    def __init__(self, details):
        super().__init__('系统整理审查报告时失败，不代表模型格式错误或能力缺失；重新调用模型不能修复此问题。')
        self.details = details


ISSUE_TEXT = {
    'MISSING_STEP': ('order', '缺少已有流程步骤', '当前流程缺少登记流程中的步骤。', '补回缺少的步骤，再检查前后衔接。'),
    'REFERENCE_GRAPH_DIFFERENCE': ('branch', '步骤衔接或判断有变化', '当前步骤的前后连接、判断或必要输入与登记参考不同。', '核对这一处变化是否符合所用实验知识，再调整连接。'),
    'INPUT_BINDING_DIFFERENCE': ('dependency', '操作所用信息的来源有变化', '该操作使用的信息与登记参考不同。', '核对该步骤应使用前一步的哪个结果，不用固定数值代替实际结果。'),
    'ENTRY_DIFFERENCE': ('scope', '流程起点有变化', '当前流程没有从登记范围的起点开始。', '确认本次任务的起点，并保留必要的准备步骤。'),
    'PHASE_DIFFERENCE': ('scope', '实验阶段有增减', '当前阶段与已登记的任务范围不一致。', '核对本次需要执行的阶段，不遗漏必要步骤。'),
    'METHOD_VALUE_DIFFERENCE': ('parameter', '已有实验条件被修改', '有明确依据的实验条件与登记值不同。', '核对该条件的来源；没有新依据时保留原条件。'),
    'UNREVIEWED_STEP': ('scope', '增加了尚未核对的步骤', '当前流程包含登记范围之外的步骤。', '先确认新增步骤的知识依据，不直接加入正式流程。'),
    'WORKFLOW_CONTRACT': ('dependency', '流程连接或输入引用需核对', '流程结构检查发现连接或输入引用不一致。', '核对前后步骤及结果来源；具体位置可展开技术记录查看。'),
}


def contracts(context, role):
    if role=='decomposition':
        return decomposition.contract(context)
    inventory = capability_inventory(context)
    issues = []
    if role == 'capability':
        for i, action in enumerate(inventory['uncovered_actions']):
            issues.append(dict(id=f'unbound_{i}',category='capability',step_ids=action['step_ids'],
                title=action['step']+' 动作尚未编排',description='“'+action['name']+'”未对应到元操作。',
                suggestion=action['reason']))
        for call in inventory['calls']:
            if not call['found']:
                issues.append({'id': 'missing_' + call['step_id'], 'category': 'capability',
                    'step_ids': [call['step_id']], 'title': '缺少可用操作',
                    'description': '操作“' + call['label'] + '”未找到可用的能力库条目。',
                    'suggestion': '先确认是否已有同用途操作；确需新增时，由用户批准后再加入能力库。'})
    elif role == 'ordering':
        for index, issue in enumerate(context['hard_checks']['issues']):
            if issue['code'] not in ISSUE_TEXT:
                continue
            category, title, description, suggestion = ISSUE_TEXT[issue['code']]
            issues.append({'id': f'logic_{index}', 'category': category,
                'step_ids': [issue['step_id']] if issue.get('step_id') else [],
                'title': title, 'description': description, 'suggestion': suggestion})
    questions = []
    for rule in assigned_rules(context['knowledge'], role):
        if role == 'capability':
            choices = [{'id': inventory['verdict'], 'label': '全部动作均已覆盖' if inventory['verdict'] == 'pass' else '存在尚未编排或没有可用元操作的动作'}]
        else:
            choices = [{'id': 'pass', 'label': '当前规划符合本项约束'},
                       {'id': 'unknown', 'label': '所给知识不足以判定本项的适用性'}]
            if issues and role == 'ordering':
                choices.append({'id': 'fail', 'label': '存在所列规划问题，需选择具体问题'})
        questions.append({'id': rule['id'], 'rule': rule['text'], 'choices': choices,
                          'allowed_issue_ids': [i['id'] for i in issues]})
    views = []
    if role == 'visualization':
        source_phases = {p['id']: p for p in context['scenario']['phases']}
        parameters = context['workflow']['parameters']
        for phase in context['workflow']['phases']:
            source = source_phases.get(phase['id'])
            if source is None:
                raise ValueError('流程包含未登记阶段，不能为其生成未经核对的展示选项')
            diagram = source.get('diagram', {})
            title = re.sub(r'^\d+[.、]\s*', '', source['label'])
            template = diagram.get('subtitle') or '按既定步骤完成操作，异常时停止并复核。'
            absent = any(key not in parameters for key in re.findall(r'\{\{([a-z0-9_]+)\}\}', template))
            if absent:
                template = diagram.get('subtitle_without_parameters') or template
            subtitle = re.sub(r'\{\{([a-z0-9_]+)\}\}', lambda m: str(parameters[m[1]]['value'])
                if m[1] in parameters else '本次确认量', template)
            views.append({'phase_id': phase['id'], 'titles': [{'id': 'registered', 'text': title}],
                'subtitles': [{'id': 'registered', 'text': subtitle}]})
    notice = '只允许选择这里列出的编号。不得新增判断项、问题、文字、参数或阶段。'
    if role == 'ordering' and context['workflow'].get('order_evidence'):
        questions.extend(document_order.questions(context['workflow']['order_evidence']))
        notice += ('若有 prior: 问题，结合 order_evidence、phase_steps 及适用知识推断必要前序。'
                   '区分初始材料和步骤产出。不能仅因相邻、共用设备或未注明前序就判定依赖。'
                   'depends 必须在 issue_ids 中列出必要前序编号，其他选项留空。无法判断选 unknown。')
    if role in document_audit.TOPICS and context['workflow'].get('source_type')=='workflow_document':
        questions.extend(document_audit.questions(context['workflow'],role))
        notice += ('逐步检查 audit: 各项，review 时用图中步骤编号定位，原句编号仅用于查证。'
                   '忽略其他角色的结论，不推测外部操作。顺序问题按使用步骤、后续来源成对列出。'
                   'feedback_steps 是有反馈判断的原句。原句提供结束条件且有反馈时，不因预览没画回路报错。')
    return {'questions': questions, 'issues': issues, 'views': views,
            'parameter_markers': phase_user_parameters(context['workflow']),
            'notice': notice}


def response_schema(contract):
    schema = DecisionOutput.model_json_schema()
    schema['properties']['decisions']['items'] = {'oneOf': [
        {'type': 'object', 'additionalProperties': False, 'required': ['question_id', 'choice_id', 'issue_ids'],
         'properties': {'question_id': {'const': q['id']},
                        'choice_id': {'enum': [c['id'] for c in q['choices']]},
                        'issue_ids': {'type': 'array', 'items': {'enum': q['allowed_issue_ids']} if q['allowed_issue_ids'] else {'not': {}},
                                      'uniqueItems': True, 'maxItems': min(MAX_ISSUE_IDS, len(q['allowed_issue_ids']))}}} for q in contract['questions']]}
    if contract['views']:
        schema['properties']['views']['items'] = {'oneOf': [
            {'type': 'object', 'additionalProperties': False, 'required': ['phase_id', 'title_choice', 'subtitle_choice'],
             'properties': {'phase_id': {'const': v['phase_id']},
                            'title_choice': {'enum': [c['id'] for c in v['titles']]},
                            'subtitle_choice': {'enum': [c['id'] for c in v['subtitles']]}}} for v in contract['views']]}
    else:
        schema['properties']['views']['maxItems'] = 0
    return schema


def materialize(raw, contract, role, context):
    selection = DecisionOutput.model_validate(raw)
    questions = {q['id']: q for q in contract['questions']}
    if len(selection.decisions) != len(questions) or {d.question_id for d in selection.decisions} != set(questions):
        raise ValueError('必须逐项选择已给出的判断项，不能增加、遗漏或重复')
    if role=='decomposition':
        return decomposition.report(selection,contract)
    checks, selected_issues, prior = [], set(), {}
    audits = {}
    for choice in selection.decisions:
        question = questions[choice.question_id]
        if len(choice.issue_ids) != len(set(choice.issue_ids)):
            raise ValueError('同一判断项内不能重复选择问题编号')
        options = {c['id']: c['label'] for c in question['choices']}
        if choice.choice_id not in options or not set(choice.issue_ids) <= set(question['allowed_issue_ids']):
            raise ValueError('判断结论或问题编号不在程序给定的有限选项中')
        if 'topic' in question:
            if (choice.choice_id == 'review') != bool(choice.issue_ids):
                raise ValueError('需核对时必须选择具体步骤，通过时不能附带步骤')
            audits[question['topic']] = choice.issue_ids
            continue
        if 'target' in question:
            if (choice.choice_id == 'depends') != bool(choice.issue_ids):
                raise ValueError('只有选择依赖其他步骤时才必须列出前序编号')
            prior[question['target']] = choice
            continue
        if choice.choice_id == 'fail' and not choice.issue_ids:
            raise ValueError('发现问题时必须选择程序列出的具体问题')
        if choice.choice_id != 'fail' and choice.issue_ids:
            raise ValueError('只有发现问题时才可引用问题项')
        selected_issues.update(choice.issue_ids)
        checks.append({'rule_id': choice.question_id, 'verdict': choice.choice_id, 'step_ids': [], 'note': options[choice.choice_id]})
    findings = [{k: v for k, v in issue.items() if k != 'id'} for issue in contract['issues']
                if role=='capability' or issue['id'] in selected_issues]
    unknown = any(c['verdict'] == 'unknown' for c in checks)
    if unknown:
        findings.append({'category': 'scope', 'step_ids': [], 'title': '有知识条目的适用范围需核对',
            'description': '模型未能从当前给出的知识中确定部分约束是否适用于本次任务。',
            'suggestion': '展开规则记录核对对应条目；不需要因此填写设备或外部接口参数。'})
    inferred, conflicts = [], []
    if role == 'ordering' and context['workflow'].get('order_evidence'):
        conflicts = [i['finding'] for i in context['hard_checks']['issues'] if i['code']=='DOCUMENT_ORDER']
        pending, inferred = document_order.assess(context['workflow'],prior)
        findings = conflicts + pending + findings
        unknown = unknown or bool(pending)
    if audits:
        errors, pending = document_audit.review(context['workflow'],role,audits)
        conflicts.extend(errors)
        findings = errors + findings + pending
        unknown = unknown or bool(pending)
    coverage, phases = [], []
    if role == 'capability':
        inventory = capability_inventory(context)
        known = {o['id'] for o in context['library']['meta_operations']}
        coverage = [{'phase_id': c['phase_id'], 'step_ids': [c['step_id']],
            'operation_ids': [c['operation_id']] if c['operation_id'] in known else [],
            'verdict': 'matched' if c['found'] else 'missing', 'note': '已在能力库找到' if c['found'] else '未找到可用操作'} for c in inventory['calls']]
    view_options = {v['phase_id']: v for v in contract['views']}
    if len(selection.views) != len(view_options) or {v.phase_id for v in selection.views} != set(view_options):
        raise ValueError('图形阶段选择必须与程序给出的阶段完整对应')
    for view in selection.views:
        options = view_options[view.phase_id]
        titles, subtitles = ({c['id']: c['text'] for c in options[key]} for key in ('titles', 'subtitles'))
        if view.title_choice not in titles or view.subtitle_choice not in subtitles:
            raise ValueError('流程图只能选择已登记的专业表述，不能自由生成文字')
        phases.append({'phase_id': view.phase_id, 'title': titles[view.title_choice], 'subtitle': subtitles[view.subtitle_choice],
                       'parameter_fields': contract['parameter_markers'][view.phase_id]})
    verdict = 'fail' if conflicts or any(c['verdict'] == 'fail' for c in checks) else 'unknown' if unknown else 'pass'
    summary = {'capability': '已核对动作覆盖情况和元操作库；参数和设备接入不参与本项判断。',
               'ordering': '仅核对所给知识中的步骤先后、依赖、判断与任务范围。',
               'visualization': '按已登记的专业表述生成流程预览，未填写的实验参数在对应步骤中标记。'}[role]
    if role == 'ordering' and context['workflow'].get('order_evidence'):
        summary = (f'发现 {len(conflicts)} 处明确的步骤顺序或引用错误。' if conflicts else
                   '未发现明确的顺序错误，部分信息不足以判断。' if unknown else '未发现步骤顺序冲突。')
        if inferred:
            summary += ' 根据步骤内容推断：' + '；'.join(inferred[:8])[:800] + ('等。' if len(inferred)>8 else '。')
    if role=='visualization' and audits:
        summary = f'已生成预览。发现 {len(conflicts)} 处明确差异，另有 {len(findings)-len(conflicts)} 处需核对。'
    try:
        return AgentResponse.model_validate({'verdict': verdict, 'summary': summary, 'checks': checks,
            'coverage': coverage, 'phases': phases, 'findings': findings, 'recommendations': []})
    except ValidationError as exc:
        details = [{'field': '.'.join(str(k) for k in e['loc']), 'type': e['type'], 'message': e['msg'][:240]}
                   for e in exc.errors(include_input=False, include_url=False)[:10]]
        raise ReportAssemblyError(details) from exc
