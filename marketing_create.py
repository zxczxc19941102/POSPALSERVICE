"""Independent native create contracts; no edit action, fabricated record or browser fallback.

The official create branch uses id=0. This sentinel is part of the observed API
contract, not an existing-record identity. Unsupported rule editors fail closed.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import datetime
import json
import re
import threading
from typing import Any, Callable
from urllib.parse import urljoin, urlsplit

from marketing import PAGES, MarketingPageUnavailable
from marketing_actions import _visible
from marketing_native import NativeError, NativeUncertain, positive, script_flag, server_message
from marketing_query import MarketingQuery, MarketingReader
from mobile_verification import checked_origin
from reports import Fragment, ReportPage

CREATE_KINDS = ('pass', 'coupon', 'prepaid', 'shopping', 'privilege')
CREATE_LABELS = {'pass': '新增次卡', 'coupon': '创建优惠券', 'prepaid': '创建预付卡',
                 'shopping': '新增购物卡', 'privilege': '新增权益卡'}
SAVE_PATHS = {'pass': '/PassProduct/SavePassProduct', 'prepaid': '/PrepaidCard/SaveRule',
              'shopping': '/ShoppingCard/SaveRule',
              'coupon': '/Promotion/SavePromotionRuleWithPromotionCashBack',
              'privilege': '/CustomerPrivilegeCard/SaveRule'}
READ_PATHS = frozenset({'/Category/LoadCategoryDDLJson', '/PassProduct/LoadPassProductCategorys'})
YES_NO = (('否', 0), ('是', 1))
LIMITS = (('不限制', 0), ('每日限制次数', 1), ('每周限制次数', 2), ('每月限制次数', 3))


def create_entry(html: str, kind: str) -> str:
    """Only recognize the actual visible official entry (including div buttons)."""
    if kind not in CREATE_KINDS:
        return ''
    fragment = Fragment(html)
    for tag in ('div', 'a', 'button', 'input'):
        for node in fragment.root.walk(tag):
            if node.attrs.get('id') == 'btnAdd' and _visible(node):
                if any(key in node.attrs for key in ('disabled', 'hidden')) or node.attrs.get('aria-disabled') == 'true':
                    continue
                label = node.text() or node.attrs.get('value', '')
                if label == CREATE_LABELS[kind]:
                    return label
    return ''


@dataclass(frozen=True)
class CreateField:
    """Verified native control; dependencies do not alter the underlying value."""
    key: str
    label: str
    kind: str = 'text'
    default: Any = ''
    choices: tuple = ()
    required: bool = False
    section: str = '基本设置'
    when: tuple[str, tuple] | None = None
    date_min: str = ''
    date_max: str = ''


@dataclass
class CreateDraft:
    kind: str
    store: str
    label: str
    fields: list[CreateField]
    stores: list[tuple[str, str]]
    html: str = field(repr=False)
    write_block: str = ''
    boundaries: tuple[str, ...] = ()
    official_summary: str = ''


def create_fields(kind: str, html: str) -> tuple[list[CreateField], str, tuple[str, ...]]:
    """Use observed create defaults, never copy an existing record as a template."""
    F = CreateField
    fields = [F('assignUserIds', '使用门店', 'stores')]
    if kind == 'pass':
        fields += [F('passProductType', '次卡类型', 'choice', 0, (('商品次卡', 0),)),
                   F('description', '次卡名称', required=True),
                   F('passproductCategoryName', '次卡分类', 'category'),
                   F('productUid', '消费商品', 'product', required=True),
                   F('timeLimitable', '是否限制使用次数', 'choice', 1, YES_NO),
                   F('times', '可用次数', 'int', required=True, when=('timeLimitable', (1,))),
                   F('price', '销售价格', 'money', required=True)]
        time_options = [('不限制', 0), ('限制使用天数', 1), ('固定使用日期', 2)]
        if script_flag(html, 'hasDurationInMinutes'):
            time_options.append(('限制使用时长', 3))
        fields += [F('timeLimitType', '有效时间', 'choice', 0, tuple(time_options), section='有效期与使用限制'),
                   F('durationInDays', '有效天数', 'int', required=True, section='有效期与使用限制', when=('timeLimitType', (1,))),
                   F('durationActivateMode', '生效方式', 'choice', 0, (('购买当天生效', 0), ('首次使用生效', 1)), section='有效期与使用限制', when=('timeLimitType', (1,))),
                   F('startDate', '开始日期', 'date', required=True, section='有效期与使用限制', when=('timeLimitType', (2,))),
                   F('endDate', '结束日期', 'date', required=True, section='有效期与使用限制', when=('timeLimitType', (2,))),
                   F('durationInMinutes', '有效时长（分钟）', 'int', required=True, section='有效期与使用限制', when=('timeLimitType', (3,))),
                   F('usageLimitType', '使用限制', 'choice', 0, LIMITS, section='有效期与使用限制'),
                   F('usageLimitTimes', '限制次数', 'int', required=True, section='有效期与使用限制', when=('usageLimitType', (1, 2, 3))),
                   F('showInRShop', '是否在实体店销售', 'choice', 1, YES_NO, section='销售设置'),
                   F('showInEshop', '是否在线上销售', 'choice', 1, YES_NO, section='销售设置'),
                   F('selfrefundable', '过期自动退回余额', 'choice', 0, YES_NO, section='销售设置'),
                   F('forPromotion', '是否参与促销', 'choice', int(script_flag(html, 'isOpenPassProductPromotion')), YES_NO, section='销售设置'),
                   F('usageLimitInCreated', '是否只在购卡门店使用', 'choice', 0, YES_NO, section='销售设置'),
                   F('hasGuiderCommission', '是否提成', 'choice', 0, YES_NO, section='提成与说明'),
                   F('commissionType', '提成方式', 'choice', '', (('固定金额', '1'), ('销售价百分比', '2'), ('导购员提成百分比', '3'), ('销售价 x 导购员提成百分比 x %', '4')), section='提成与说明', when=('hasGuiderCommission', (1,))),
                   F('commissionValue', '提成参数', 'money', required=True, section='提成与说明', when=('commissionType', ('1', '2', '4'))),
                   F('instructions', '说明', 'multiline', section='提成与说明')]
        # These values require additional official selectors/flows, not guessed IDs.
        return fields, '', ('套餐次卡、新增消费商品、图片上传未适配，不能在本窗口执行。',)
    if kind == 'prepaid':
        fields += [F('name', '预付卡名', required=True), F('editCardAmount', '可编辑金额', 'choice', 0, YES_NO),
                   F('cardAmount', '卡面金额', 'money', required=True, when=('editCardAmount', (0,))),
                   F('sellPrice', '销售价格', 'money', required=True, when=('editCardAmount', (0,))),
                   F('beginDateTime', '开始日期', 'date'), F('endDateTime', '结束日期', 'date'),
                   F('sellInEShop', '售卡范围 · 网店', 'choice', False, (('否', False), ('是', True)), section='销售设置'),
                   F('sellInRShop', '售卡范围 · 实体店', 'choice', False, (('否', False), ('是', True)), section='销售设置'),
                   F('isAllowBindMember', '是否允许绑定会员', 'choice', 1, YES_NO, section='销售设置'),
                   F('allowTransfer', '是否支持转赠（网店）', 'choice', 0, YES_NO, section='销售设置', when=('isAllowBindMember', (1,))),
                   F('allowTransferForRshop', '是否支持转赠（实体店）', 'choice', 0, YES_NO, section='销售设置', when=('isAllowBindMember', (1,))),
                   F('enjoyCustomerDiscount', '会员折上折', 'choice', 1, YES_NO, section='销售设置'),
                   F('posPayCheckPwd', 'POS端支付验证密码', 'choice', 0, YES_NO, section='销售设置'),
                   F('remarks', '说明', 'multiline', section='说明')]
        if not script_flag(html, 'hasEditPrepaidShoppingCardAuth'):
            fields += scope_fields()
        return fields, '', ('关联购物卡及卡面图片上传未适配。',)
    if kind == 'shopping':
        fields = [F('allowSell', '允许售卖', 'choice', 1, YES_NO), *fields,
                  F('name', '购物卡名', required=True),
                  F('isForever', '使用期限', 'choice', '1', (('永久有效', '1'), ('限制使用天数', '0'))),
                  F('durationInDays', '有效天数', 'int', required=True, when=('isForever', ('0',))),
                  F('payLimit', '单笔最高可用比例（%）', 'money')]
        fields += scope_fields()
        # The optional cross-store control is account-specific and is not guessed.
        fragment = Fragment(html)
        flags = [n.attrs.get('value') for n in fragment.root.walk('input') if n.attrs.get('id') == 'showDiffStoreUseDiv']
        if flags == ['True']:
            return fields, '当前账号启用了跨店消费控制；该新增分支尚未完整核验，禁止提交。', ('分类折扣与特殊商品折扣未适配。',)
        return fields, '', ('分类折扣与特殊商品折扣未适配，本窗口只创建无额外折扣的购物卡。',)
    if kind == 'coupon':
        from marketing_create_rules import coupon_fields
        return coupon_fields(F, fields, html)
    if kind == 'privilege':
        from marketing_create_rules import privilege_fields
        return privilege_fields(F, html)
    raise NativeError('未知营销新增模块')


def scope_fields() -> list[CreateField]:
    return [CreateField('scope', '购买商品分类范围', 'choice', 'all', (('全场', 'all'), ('指定分类', 'category')), section='使用商品范围'),
            CreateField('categoryUids', '指定分类', 'categories', section='使用商品范围', when=('scope', ('category',)))]


class MarketingCreateService:
    """Account-bound create transaction; one attempt, no automatic retry on ambiguity."""
    def __init__(self, client: Any, kind: str, store: str = '') -> None:
        if kind not in CREATE_KINDS:
            raise NativeError('该模块尚未适配新增')
        self.client, self.kind, self.requested_store = client, kind, store
        self.origin = checked_origin(client.account_origin)
        self.stopped = threading.Event()
        self._lock = threading.Lock()
        self.state = 'idle'
        self.draft: CreateDraft | None = None
        self.option_values: dict[str, set[str]] = {}

    def check(self) -> None:
        if self.stopped.is_set() or checked_origin(self.client.account_origin) != self.origin:
            raise NativeError('新增已取消或账号已切换')
        self.client._raise_if_cancelled()

    def cancel(self) -> None:
        self.stopped.set()
        if self.state == 'submitting':
            self.state = 'uncertain'

    def load(self) -> CreateDraft:
        self.check()
        reader = MarketingReader(self.client)
        try:
            context = reader.context(self.kind)
        except MarketingPageUnavailable as exc:
            raise NativeError(str(exc)) from None
        html = reader.context_html[self.kind]
        label = create_entry(html, self.kind)
        if not label:
            raise NativeError('当前账号或门店没有官方新增入口')
        store = self.requested_store or context.current_store
        allowed = {str(value) for _, value in context.stores} | {str(context.current_store)}
        if not store or store not in allowed or not re.fullmatch(r'\d{1,24}', store):
            raise NativeError('当前门店无新增权限，请重新查询后选择有效门店')
        # Official selectors bind a selected store; a parent account is not permission
        # to invent store context for a different branch.
        fields, block, limits = create_fields(self.kind, html)
        if store != context.current_store:
            block = '跨门店新增权限尚未核验，请切换到对应门店账号操作。'
        if self.kind == 'privilege':
            self.check()
            response = self.client._request('GET', self.origin + '/CustomerPrivilegeCard/RuleDetail',
                params={'userId':store,'uid':'0'}, allow_redirects=False)
            target = urlsplit(str(response.url))
            if response.status_code != 200 or target.netloc != urlsplit(self.origin).netloc or target.path != '/CustomerPrivilegeCard/RuleDetail':
                raise NativeError('权益卡新增页面不可用，请重新登录后查询')
            detail_html = response.content.decode('utf-8-sig')
            if not any(marker in detail_html for marker in ('id="mainDiv"', "id='mainDiv'")):
                raise NativeError('后台未返回完整的权益卡新增表单')
            html = detail_html
        if context.parent:
            block = '总店新增和下发门店规则尚未完整核验，禁止提交。'
        options = tuple(context.coupon_types)
        if self.kind == 'coupon':
            fields = [replace(f, choices=options) if f.key == 'couponType' else f for f in fields]
            from marketing_dates import coupon_date_bounds
            bounds = coupon_date_bounds(html)
            if len(bounds) != 4:
                # Read only the official same-origin calendar initialization, never evaluate it.
                for node in Fragment(html).root.walk('script'):
                    src = urljoin(self.origin + '/', node.attrs.get('src', ''))
                    parsed = urlsplit(src)
                    if (parsed.scheme != 'https' or parsed.netloc != urlsplit(self.origin).netloc
                            or parsed.path.lower() != '/scripts/website.promotion.coupon.js'):
                        continue
                    self.check()
                    response = self.client._request('GET', src, allow_redirects=False)
                    self.check()
                    if response.status_code == 200 and len(response.content) <= 4_000_000:
                        bounds.update(coupon_date_bounds(response.content.decode('utf-8-sig')))
                    break
            if len(bounds) != 4:
                block = block or '后台日期选择范围未能核验，请重新读取；禁止提交未核验日期。'
            fields = [replace(f, date_min=bounds[f.key][0], date_max=bounds[f.key][1])
                      if f.key in bounds else f for f in fields]
        fragment = Fragment(html)
        areas = [n for n in fragment.root.walk('div') if n.attrs.get('id') in ('editArea','mainDiv')]
        if block:
            # Unverified branches present only official read-only labels, never guessed options.
            fields = []
        summary = areas[0].text() if areas else ''
        self.check()
        self.draft = CreateDraft(self.kind, store, label, fields, list(context.stores), html, block, limits, summary)
        return self.draft

    def read_options(self, kind: str) -> list[dict]:
        """Read selectors only when requested, not every time a dialog opens."""
        self.check()
        if kind not in ('product','category','categories'):
            raise NativeError('未知的新增选项类型')
        if not self.draft:
            raise NativeError('请先读取新增表单')
        if kind == 'product':
            products = self.client.get_products()
            self.check()
            result = [{'text': '%s  %s' % (p.get('barcode', ''), p.get('name', '')),
                     'value': p['product_uid'], 'name': p.get('name',''), 'pinyin': p.get('search_initials', p.get('pinyin',''))}
                    for p in products if re.fullmatch(r'\d{1,24}', str(p.get('product_uid', '')))]
            self.option_values['product'] = {x['value'] for x in result}
            return result
        path = '/PassProduct/LoadPassProductCategorys' if kind == 'category' else '/Category/LoadCategoryDDLJson'
        data = self._request(path, {'userId': self.draft.store})
        choices = data.get('categorys')
        if not isinstance(choices, list):
            raise NativeError('后台未返回有效分类列表')
        output = []
        for item in choices:
            if not isinstance(item, dict):
                continue
            value, text = item.get('txtUid', item.get('uid')), item.get('name')
            if kind == 'category':
                value = item.get('id')
            if text is not None and re.fullmatch(r'\d{1,24}', str(value)):
                output.append({'text': str(text), 'value': str(value)})
        self.option_values[kind] = {x['value'] for x in output}
        if kind == 'category':
            self.option_values['category_names'] = {x['text'] for x in output}
        return output

    def _request(self, path: str, data: dict, *, write: bool = False) -> dict:
        allowed = {SAVE_PATHS.get(self.kind)} if write else READ_PATHS
        if path not in allowed:
            raise NativeError('未核验的新增接口，禁止请求')
        self.check()
        try:
            response = self.client._request('POST', self.origin + path, data=data, allow_redirects=False,
                headers={'Referer': self.origin + PAGES[self.kind][1], 'X-Requested-With': 'XMLHttpRequest'})
            target = urlsplit(str(response.url))
            if response.status_code != 200 or target.scheme != 'https' or target.netloc != urlsplit(self.origin).netloc or target.path != path:
                raise ValueError('Unexpected HTTP result')
            result = json.loads(response.content.decode('utf-8-sig'))
            if not isinstance(result, dict) or not isinstance(result.get('successed'), bool):
                raise ValueError('Unexpected response')
        except Exception:
            if write:
                self.state = 'uncertain'
                raise NativeUncertain('新增结果不确定，请重新查询后台核对；禁止自动重试或重复提交。') from None
            raise NativeError('读取失败：登录失效、网络超时或无访问权限') from None
        if not result['successed']:
            if write:
                self.state = 'rejected'
            raise NativeError(server_message(result, '后台拒绝本次请求'))
        if not write:
            self.check()
        return result

    @staticmethod
    def field_visible(field: CreateField, fields: dict[str, CreateField], values: dict) -> bool:
        """Resolve dependent controls transitively; hidden parent settings stay inactive."""
        seen: set[str] = set()
        while field.when:
            parent, options = field.when
            if parent in seen or values.get(parent) not in options:
                return False
            seen.add(parent)
            if parent not in fields:
                return False
            field = fields[parent]
        return True

    @classmethod
    def field_errors(cls, draft: CreateDraft, values: dict) -> dict[str, str]:
        """Pure, IO-free validation shared by change callbacks and final submission."""
        errors: dict[str, str] = {}
        fields = {f.key: f for f in draft.fields}
        for f in draft.fields:
            if not cls.field_visible(f, fields, values):
                continue
            val = values.get(f.key, f.default)
            empty = val is None or isinstance(val, str) and not val.strip() or isinstance(val, list) and not val
            if empty:
                if f.required:
                    errors[f.key] = f.label + '不能为空'
                continue
            try:
                if f.kind == 'choice' and not any(type(val) is type(option) and val == option for _, option in f.choices):
                    raise NativeError('请选择有效的' + f.label)
                elif f.kind in ('money', 'int'):
                    positive(val, f.label, integer=f.kind == 'int', zero=f.kind == 'money')
                elif f.kind == 'date':
                    from marketing_dates import validate_date
                    validate_date(str(val), f.label, f.date_min, f.date_max)
                elif f.kind in ('stores', 'categories') and not isinstance(val, list):
                    raise NativeError(f.label + '格式不正确')
            except NativeError as exc:
                errors[f.key] = str(exc)
        for start, end in (('startDate','endDate'), ('beginDateTime','endDateTime'),
                           ('makeStartDate','makeEndDate'), ('AvailableBeginTime','AvailableEndTime')):
            if not all(key in fields and cls.field_visible(fields[key], fields, values)
                       and key not in errors and values.get(key) for key in (start, end)):
                continue
            if values[start] > values[end]:
                message = fields[start].label + '不能晚于' + fields[end].label
                errors[start] = errors[end] = message
        return errors

    def payload(self, draft: CreateDraft, values: dict) -> tuple[str, dict, str]:
        """Build only documented create branches, rejecting unadapted structures."""
        if draft is not self.draft or draft.kind != self.kind or draft.write_block:
            raise NativeError(draft.write_block or '新增表单已失效，请重新读取')
        allowed = {f.key for f in draft.fields}
        if set(values) - allowed:
            raise NativeError('存在未核验字段，禁止提交')
        v = {f.key: deepcopy(values.get(f.key, f.default)) for f in draft.fields}
        errors = self.field_errors(draft, v)
        if errors:
            raise NativeError(next(iter(errors.values())))
        fields = {f.key: f for f in draft.fields}
        for f in draft.fields:
            val = v[f.key]
            if not self.field_visible(f, fields, v):
                continue
            if f.kind in ('money','int') and str(val).strip():
                v[f.key] = positive(val, f.label, integer=f.kind == 'int', zero=f.kind == 'money')
        assigned = v.get('assignUserIds', [])
        if not isinstance(assigned, list) or not set(map(str, assigned)) <= {str(x[1]) for x in draft.stores}:
            raise NativeError('使用门店不属于当前账号')
        for start, end in [('startDate','endDate'),('beginDateTime','endDateTime')]:
            if v.get(start) and v.get(end) and v[start] > v[end]:
                raise NativeError('开始日期不能晚于结束日期')
        if self.kind == 'pass':
            if v.get('passproductCategoryName') and v['passproductCategoryName'] not in self.option_values.get('category_names', set()):
                raise NativeError('Unknown pass category')
            if not re.fullmatch(r'\d{1,24}', str(v['productUid'])) or str(v['productUid']) not in self.option_values.get('product', set()):
                raise NativeError('请从后台选择消费商品')
            r = {k: v[k] for k in ('description','productUid','timeLimitable','price','timeLimitType',
                                  'showInEshop','showInRShop','usageLimitType','selfrefundable','usageLimitInCreated','instructions')}
            r.update(id='0', createUserId=draft.store, assignUserIds=assigned, passProductType=0,
                     times=v['times'] if v['timeLimitable'] == 1 else '',
                     usageLimitTimes=v['usageLimitTimes'] if v['usageLimitType'] else '',
                     passProductPromotion={'enable': 1} if v['forPromotion'] else None, imgUrl='')
            if not (v['showInEshop'] or v['showInRShop']) or v['timeLimitType'] not in (1, 2, 3):
                r['selfrefundable'] = 0
            if v['timeLimitType'] == 1:
                r.update(durationInDays=v['durationInDays'],durationActivateMode=v['durationActivateMode'])
            elif v['timeLimitType'] == 2:
                r.update(limitBeginDateTime=v['startDate'],limitEndDateTime=v['endDate'] + ' 23:59:59')
            elif v['timeLimitType'] == 3:
                r['durationInMinutes'] = v['durationInMinutes']
            r['commissionType'] = 0
            if v['hasGuiderCommission']:
                r['commissionType'] = v['commissionType']
                if v['commissionType'] != '3':
                    r['commissionValue'] = v['commissionValue']
            if script_flag(draft.html, 'isMeiYe'):
                r['passproductCategoryName'] = v['passproductCategoryName']
            return SAVE_PATHS[self.kind], {'passProductJson': json.dumps(r, ensure_ascii=False)}, str(v['description']).strip()
        if self.kind == 'prepaid':
            keys = ('name','remarks','beginDateTime','endDateTime','editCardAmount','isAllowBindMember',
                    'enjoyCustomerDiscount')
            r = {k: v[k] for k in keys}
            r.update(id='0', userId=draft.store, assignUserIds=assigned, prepaidCardType=0,
                     sellInEShop=1 if v['sellInEShop'] else 0, sellInRShop=1 if v['sellInRShop'] else 0,
                     shoppingCardRuleUserId=None, shoppingCardRuleUid=None,
                     cardAmount=0 if v['editCardAmount'] else v['cardAmount'],
                     sellPrice=0 if v['editCardAmount'] else v['sellPrice'],
                     allowTransfer=v['allowTransfer'] if v['isAllowBindMember'] and v['sellInEShop'] else 0,
                     allowTransferForRshop=v['allowTransferForRshop'] if v['isAllowBindMember'] and v['sellInRShop'] else 0,
                     posPayCheckPwd=1 if v['posPayCheckPwd'] else None, cardImgUrl='')
            if not script_flag(draft.html,'hasEditPrepaidShoppingCardAuth'):
                r['productSelectionRule'] = self._scope(v, prepaid=True)
            return SAVE_PATHS[self.kind], {'ruleJson':json.dumps(r,ensure_ascii=False)},str(v['name']).strip()
        if self.kind == 'coupon':
            from marketing_create_rules import coupon_payload
            return coupon_payload(draft, v, assigned)
        if self.kind == 'privilege':
            from marketing_create_rules import privilege_payload
            if any(str(x) not in {value for _,value in draft.stores} for x in v['AssignmentUserIds']):
                raise NativeError('Selected store is not authorized')
            return privilege_payload(draft, v, self.option_values.get('product',set()))
        if self.kind == 'shopping':
            if v['payLimit'] and float(v['payLimit']) > 100:
                raise NativeError('单笔最高可用比例不能大于100%')
            r = dict(id='0',userId=draft.store,assignUserIds=assigned,name=str(v['name']).strip(),
                     payLimit=v['payLimit'],allowSell=v['allowSell'],
                     durationInDays=None if v['isForever']=='1' else v['durationInDays'],productSelectionRule=self._scope(v))
            return SAVE_PATHS[self.kind], {'ruleJson':json.dumps(r,ensure_ascii=False), 'promotionProductDiscountsJson':'[]'},r['name']
        raise NativeError('该模块的新增保存契约尚未全部核验，禁止提交')

    def _scope(self, values: dict, *, prepaid: bool = False) -> dict | None:
        if values['scope'] == 'all':
            return {'ruleItems': []} if prepaid else None
        categories = values.get('categoryUids')
        if not isinstance(categories, list) or not categories or any(str(x) not in self.option_values.get('categories',set()) for x in categories):
            raise NativeError('请从后台选择至少一个商品分类')
        rule = {'ruleItems':[{'entityType':'category','entityKey':str(x),'includeType':1} for x in categories]}
        if not prepaid:
            rule['isIncludeAll'] = 0
        return rule

    def snapshot(self, store: str):
        """Read all coupon pages with cancellation and consistency checks."""
        reader=MarketingReader(self.client)
        query=MarketingQuery(store=store)
        page=reader.query(self.kind,query)
        if self.kind!='coupon':
            return page
        rows=list(page.rows)
        if page.total>10000:
            raise NativeError('Too many coupons for a safe creation snapshot')
        index=1
        while len(rows)<page.total:
            self.check()
            index+=1
            following=reader.query(self.kind,query,index,50)
            if not following.rows or following.total!=page.total or index>201:
                raise NativeError('Coupon snapshot changed; query again before creating')
            rows.extend(following.rows)
            self.stopped.wait(.1)
        if len(rows)!=page.total:
            raise NativeError('Coupon pagination is incomplete')
        return ReportPage(page.columns,rows,page.total,complete=True)

    def save(self, draft: CreateDraft, values: dict, notify: Callable[[str], None] = lambda _m: None) -> dict:
        """No retries; re-check permission then dispatch one explicit user submission."""
        if not self._lock.acquire(blocking=False):
            raise NativeError('正在提交，请勿重复点击')
        try:
            if self.state not in ('idle','rejected'):
                raise NativeUncertain('本次新增已提交或结果不确定，请先查询后台核对')
            self.check()
            notify('0% \u00b7 \u6b63\u5728\u6821\u9a8c\u65b0\u589e\u53c2\u6570')
            path, data, name = self.payload(draft, values)
            notify('10% · 正在复核账号、门店与新增权限')
            fresh = self.load()
            self.draft = draft
            if fresh.write_block:
                raise NativeError(fresh.write_block)
            if fresh.fields != draft.fields or fresh.stores != draft.stores:
                raise NativeError('Official create contract or store permission changed; reload before saving')
            if fresh.store != draft.store or fresh.write_block:
                raise NativeError(fresh.write_block or '门店已变化，禁止提交')
            self.check()
            # Read snapshot before submitting. No write is sent if this read fails.
            before = self.snapshot(draft.store)
            self.check()
            if not before.complete:
                raise NativeError('Create preflight requires a complete read-only snapshot')
            notify('40% · 正在提交，请勿重复操作')
            self.state = 'submitting'
            result = self._request(path, data, write=True)
            self.state = 'committed'
            notify('75% · 后台已接受，正在重新查询核对')
            try:
                self.check()
                after = self.snapshot(draft.store)
                # A returned success is not proof that a newly visible row matches this request.
                old = {tuple(row.values) for row in before.rows}
                found = [row for row in after.rows if tuple(row.values) not in old and name in row.values]
                verified = (len(found) == 1 and after.complete and before.complete
                            and after.total == before.total + 1)
            except Exception:
                verified = False
            notify('100% · 新增成功并已读回核对' if verified else '100% · 后台已接受；读回未能唯一核对，请手动查询，勿重复新增')
            return {'successed':True,'verified':verified}
        finally:
            self._lock.release()
