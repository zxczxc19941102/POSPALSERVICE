"""Verified native marketing requests; no browser, evaluated JS, or automatic issuance."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
import threading
from typing import Any
from urllib.parse import urlsplit

from marketing import PAGES, MarketingPageUnavailable, MarketingControls
from marketing_actions import MarketingAction, prepare_action
from marketing_query import MarketingQuery, MarketingReader
from mobile_verification import checked_origin
from reports import Fragment, ReportRow, cells, display_text, span


class NativeError(MarketingPageUnavailable):
    """A safe error message, including plain-text MSG returned by the server."""


class NativeUncertain(NativeError):
    """A request may have been applied; never automatically repeat it."""


def server_message(data: dict, fallback: str) -> str:
    """Render the real server MSG as text, not executable HTML or Python repr."""
    message = next((data[k] for k in ('MSG', 'msg', 'Msg', 'message', 'Message')
                    if isinstance(data.get(k), str) and data[k].strip()), None)
    if not isinstance(message, str) or not message.strip():
        return fallback
    return Fragment(message).root.text().strip() or fallback


def script_string(html: str, name: str) -> str:
    """Read a single observed scalar without evaluating server JavaScript."""
    match = re.search(r'\b' + re.escape(name) + r'\s*=\s*[\'\"]([^\'\"]*)[\'\"]', html)
    return match.group(1) if match else ''


def script_flag(html: str, name: str) -> bool:
    match = re.search(r"\b" + re.escape(name) + r"\s*=\s*(?:['\"](true|false)['\"]|(true|false))", html, re.I)
    return bool(match and (match.group(1) or match.group(2)).lower() == 'true')


def positive(value: Any, label: str, *, integer: bool = False, zero: bool = False) -> str:
    text = str(value).strip()
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise NativeError(label + '请输入有效数字') from None
    if not number.is_finite() or number < 0 or (not zero and number == 0) or (integer and not re.fullmatch(r'[0-9]+', text)):
        raise NativeError(label + ('请输入非负数' if zero else '请输入正数'))
    return text


@dataclass(frozen=True)
class EditField:
    key: str
    label: str
    kind: str = 'text'
    options: tuple[tuple[str, Any], ...] = ()
    readonly: bool = False


@dataclass
class NativeDraft:
    kind: str
    action: MarketingAction
    record: dict
    response: dict
    html: str
    fields: list[EditField] = field(default_factory=list)
    write_block: str = ''
    origin: str = ''
    store: str = ''


YES_NO = (('否', 0), ('是', 1))


def editor_fields(kind: str, record: dict, html: str) -> tuple[list[EditField], str]:
    """Only expose fields backed by the observed official editor/save contract."""
    blocked = ''
    if kind == 'prepaid':
        name_locked = not script_flag(html, 'hasEditPrepaidCardNameAuth')
        fields = [EditField('name', '预付卡名称', readonly=name_locked), EditField('remarks', '备注', 'multiline'),
            EditField('prepaidCardType', '类型', 'choice', (('预付卡', 0), ('购物卡预付卡', 1)), True),
            EditField('cardAmount', '卡内金额', 'money'), EditField('sellPrice', '售价', 'money'),
            EditField('beginDateTime', '使用开始日期', 'date'), EditField('endDateTime', '使用结束日期', 'date'),
            EditField('sellInRShop', '在收银端销售', 'choice', YES_NO), EditField('sellInEShop', '在线上销售', 'choice', YES_NO),
            EditField('isAllowBindMember', '允许绑定会员', 'choice', YES_NO),
            EditField('allowTransfer', '允许线上转赠', 'choice', YES_NO), EditField('allowTransferForRshop', '允许收银端转赠', 'choice', YES_NO),
            EditField('posPayCheckPwd', '收银支付校验密码', 'choice', (('否', None), ('是', 1))),
            EditField('enjoyCustomerDiscount', '享受会员折扣', 'choice', YES_NO)]
        if record.get('prepaidcardCount', 0) > 0:
            fields = [EditField(f.key, f.label, f.kind, f.options, True) if f.key == 'isAllowBindMember' else f for f in fields]
        if record.get('editCardAmount') == 1:
            fields = [EditField(f.key, f.label, f.kind, f.options, True) if f.key in ('cardAmount', 'sellPrice') else f for f in fields]
    elif kind == 'shopping':
        fields = [EditField('name', '购物卡名称'), EditField('payLimit', '支付限额', 'money'),
            EditField('allowSell', '允许销售', 'choice', YES_NO), EditField('durationInDays', '有效天数（空为永久）', 'optional-int')]
        if record.get('promotionProductDiscountList'):
            blocked = '购物卡含有尚未核验的优惠规则，暂不允许保存'
        if 'allowDiffStoreUse' in record:
            fields.append(EditField('allowDiffStoreUse', '允许跨店使用', 'choice', YES_NO))
    elif kind == 'privilege':
        fields = [EditField('Name', '权益卡名称'), EditField('SellPrice', '售价', 'money'),
            EditField('MaxQuantity', '库存数量', 'int'), EditField('SellPersonLimit', '每人限购数量', 'int'),
            EditField('Description', '说明', 'multiline'),
            EditField('AvailableType', '有效期类型', 'choice', (('激活后立即有效', 1), ('激活后指定时间生效', 2), ('固定日期', 3)), True),
            EditField('AvailableDays', '有效天数', 'int', readonly=True), EditField('EnjoyCustomerDiscount', '享受会员折扣', 'choice', (('否', False), ('是', True))),
            EditField('ActiveAtBuyTime', '购买时激活', 'choice', YES_NO)]
        # A record response is not an edit DTO: rewriting it can lose cron, gift or discount settings.
        blocked = '' if record.get('PromotionTypeName') in ('PrivilegeCardDiscount', 'PrivilegeCardCashBack') else '后台权益类型尚未核验，暂不允许保存'
        if record.get('PromotionTypeName') == 'PrivilegeCardDiscount' and not record.get('PrivilegeDiscount'):
            blocked = '后台未完整返回折扣规则，暂不允许保存'
        fields += [EditField('AvailableAfterDays', '激活后生效天数', 'int', readonly=True),
            EditField('AvailableBeginTime', '有效开始日期', 'date', readonly=True),
            EditField('AvailableEndTime', '有效结束日期', 'date', readonly=True),
            EditField('Superimpose', '有效期叠加', 'choice', YES_NO, True),
            EditField('Enable', '启用权益卡', 'choice', YES_NO),
            EditField('UsageLimitType', '使用周期', 'choice', (('不限制', 0), ('每日限制次数', 1), ('每周限制次数', 2), ('每月限制次数', 3)), bool(record.get('IsEditNewVersionRule'))),
            EditField('@usageMode', '使用限制方式', 'choice', ((('限制使用次数', '0'), ('按优惠项目独立限制', '1'), ('限制使用单数', '2')) if record.get('UsageLimitTypeForItem')
                       else (('限制使用次数', '0'), ('限制使用单数', '2'))),
                      bool(record.get('IsEditNewVersionRule') or record.get('UsageLimitTypeForItem'))),
            EditField('UsageLimitTimes', '限制使用次数', 'int'),
            EditField('UsageLimitTicketsNum', '限制使用单数', 'int'),
            EditField('MaxDiscountableQuantity', '单笔最大优惠件数', 'optional-int'),
            EditField('DiscountHighPriceProductFirst', '优先优惠高价商品', 'choice', YES_NO),
            EditField('MaxDiscountAmount', '最大优惠金额', 'optional-money'),
            EditField('FirstSpecialOffer', '首次特惠售价', 'optional-money'),
            EditField('BuyLimitTobeActivateNum', '待激活卡购买限制', 'optional-int'),
            EditField('BuyLimitCardAvailableDays', '剩余有效天数购买限制', 'optional-int'),
            EditField('BuyLimitAvailableNum', '有效卡购买限制', 'optional-int')]
    elif kind == 'gift':
        fields = [EditField('name', '礼品包名称'), EditField('startDatetime', '领取开始日期', 'date'),
            EditField('endDatetime', '领取结束日期', 'date'), EditField('sellPrice', '销售价格', 'money'),
            EditField('showInEshop', '网店销售', 'choice', YES_NO), EditField('showInRshop', '收银端销售', 'choice', YES_NO),
            EditField('sellPersonLimit', '每人限购', 'optional-int'), EditField('daySellPersonLimit', '每人每天限购', 'optional-int'),
            EditField('sellTotalLimit', '销售总量限制', 'optional-int'), EditField('freeInEshop', '网店免费领取', 'choice', YES_NO),
            EditField('displayInEShopForGet', '网店显示领取', 'choice', YES_NO),
            EditField('freeGetPersonLimit', '每人领取限制', 'optional-int'), EditField('freeGetTotalLimit', '领取总量限制', 'optional-int'),
            EditField('expireAutoRefund', '到期自动退', 'choice', YES_NO, True),
            EditField('expireDays', '购买后有效天数', 'optional-int')]
    else:
        fields = [EditField('name', '优惠券名称'), EditField('internalRemark', '内部备注', 'multiline'),
            EditField('type', '优惠类型', readonly=True), EditField('startDatetime', '开始时间', 'datetime'),
            EditField('endDatetime', '结束时间', 'datetime'), EditField('cronExpression', '可用时段规则', readonly=True),
            EditField('forRShop', '用于收银端', 'choice', (('否', False), ('是', True))),
            EditField('forEShop', '用于线上', 'choice', (('否', False), ('是', True)))]
        blocked = '优惠券按券种分别提交。当前记录的完整优惠范围、叠加及制券参数尚未完成核验，暂不允许保存，以免覆盖原有设置。'
    return fields, blocked


def code_table(html: str, *, log_controls: set[str] | None = None) -> dict:
    """Preserve server columns and bind log identities to rows, ignoring filler TRs."""
    fragment = Fragment(html)
    source = fragment.rows()
    heading = next((cells(row) for row in source if any(c.tag == 'th' for c in cells(row))), [])
    if not heading:
        raise NativeError('\u540e\u53f0\u672a\u8fd4\u56de\u5238\u7801\u5217\u8868\u8868\u5934')
    labels = [display_text(cell, multiline=False) for cell in heading]
    indices = [i for i, label in enumerate(labels) if label and label not in {'\u64cd\u4f5c', '\u5168\u9009'}]
    columns = tuple(labels[i] for i in indices)
    rows, log_ids = [], []
    for row in source:
        row_cells = cells(row)
        if (not row_cells or any(c.tag == 'th' for c in row_cells)
                or set(row.attrs.get('class', '').split()) & {'blank', 'noRecord', 'hidden', 'nodis'}
                or len(row_cells) == 1 and span(row_cells[0]) > 1):
            continue
        expanded = []
        for cell in row_cells:
            expanded.extend([display_text(cell)] + [''] * (span(cell) - 1))
        expanded += [''] * max(0, len(heading) - len(expanded))
        values = tuple(expanded[i] or '-' for i in indices)
        if not any(value != '-' for value in values):
            continue
        log_id = ''
        if log_controls:
            anchors = [n for n in row.walk('a') if set(n.attrs.get('class', '').split()) & log_controls]
            ids = {n.attrs.get('data', '') for n in anchors}
            if len(ids) == 1:
                candidate = next(iter(ids))
                if re.fullmatch(r'[0-9]{1,24}', candidate):
                    log_id = candidate
            log_ids.append(log_id)
        rows.append(ReportRow(values, uid=log_id))
    return {'columns': columns, 'rows': rows, 'log_ids': log_ids}


class NativeMarketingService:
    """Account-scoped worker service; writes require an explicit native UI confirmation."""

    def __init__(self, client: Any, kind: str, query: MarketingQuery, action: MarketingAction,
                 page: int = 1, size: int = 50) -> None:
        self.client, self.kind, self.query, self.action = client, kind, query, action
        self.page, self.size = page, size
        self.reader = MarketingReader(client)
        self.origin = checked_origin(client.account_origin)
        self.stopped = threading.Event()
        self.uncertain = False
        self.committed = False
        self.issued = False
        self.deleted = False

    def cancel(self) -> None:
        self.stopped.set()

    def check(self) -> None:
        self.client._raise_if_cancelled()
        if self.stopped.is_set() or checked_origin(self.client.account_origin) != self.origin:
            raise NativeError('操作已停止或账号已切换')

    def permission(self) -> str:
        self.check()
        prepare_action(self.reader, self.kind, self.query, self.page, self.size, self.action)
        self.check()
        return self.reader.context_html[self.kind]

    def request(self, path: str, data: dict, *, write: bool = False, params: dict | None = None, files: dict | None = None) -> dict:
        reads = {
            'custom_code': {'/Promotion/LoadCustomCodeCategoryList'},
            'prepaid': {'/PrepaidCard/FindRule', '/PrepaidCard/LoadRuleSummary',
                        '/Setting/LoadCustomPayMethodsDDLJson', '/Cashier/LoadCasheirDDLJson'},
            'shopping': {'/ShoppingCard/FindRule'},
            'privilege': {'/CustomerPrivilegeCard/GetRuleDetail'},
            'coupon': {'/Promotion/FindPromotionCoupon', '/Promotion/LoadProduceLogList',
                       '/Promotion/LoadProduceLogCodes', '/Promotion/CheckHasWechatShopVip'},
            'gift': {'/GiftPackage/LoadGiftPackage', '/GiftPackage/LoadProduceLogList',
                     '/GiftPackage/LoadProduceLogCodes', '/Promotion/CheckHasWechatShopVip'},
        }
        writes = {
            'custom_code': {'/Promotion/DeleteCustomCodeCategory', '/Promotion/SaveCustomCodeCategory'},
            'prepaid': {'/PrepaidCard/SaveRule', '/PrepaidCard/Delete', '/PrepaidCard/CreateCardByRandom', '/PrepaidCard/CreateCardByImport'},
            'shopping': {'/ShoppingCard/SaveRule', '/ShoppingCard/Delete'},
            'privilege': {'/CustomerPrivilegeCard/SaveRule', '/CustomerPrivilegeCard/DeleteRule'},
            'coupon': {'/Promotion/ProduceCouponCodes', '/Promotion/DeletePromotionRule'},
            'gift': {'/GiftPackage/ProduceGiftPackageCodes', '/GiftPackage/SaveGiftPackage', '/GiftPackage/Delete'},
        }
        if path not in (writes if write else reads).get(self.kind, set()):
            raise NativeError('\u672a\u7ecf\u6838\u9a8c\u7684\u540e\u53f0\u64cd\u4f5c\u5df2\u963b\u6b62')
        self.check()
        try:
            extra = {}
            if params is not None:
                extra['params'] = params
            if files is not None:
                extra['files'] = files
            response = self.client._request('POST', self.origin + path, data=data, allow_redirects=False, **extra,
                headers={'Referer': self.origin + PAGES[self.kind][1], 'X-Requested-With': 'XMLHttpRequest'})
            target = urlsplit(response.url)
            if target.scheme != 'https' or target.netloc != urlsplit(self.origin).netloc or 'signin' in target.path.lower():
                raise NativeError('登录已失效，请重新登录')
            if response.status_code != 200 or target.path.casefold() != path.casefold():
                raise ValueError('Unexpected HTTP result')
            result = json.loads(response.content.decode('utf-8-sig'))
        except NativeError:
            if write:
                self.uncertain = True
                raise NativeUncertain('登录或响应异常，请先重新查询核对，不可重复提交') from None
            raise
        except Exception:
            if write:
                self.uncertain = True
                raise NativeUncertain('请求结果不确定，请先重新查询后台，切勿重复提交') from None
            raise NativeError('后台数据读取失败，请稍后重试') from None
        # Cancellation cannot undo a request already sent to the server.
        if write and self.stopped.is_set():
            self.uncertain = True
        self.check()
        if not isinstance(result, dict):
            if write:
                self.uncertain = True
                raise NativeUncertain('后台响应格式异常，请先查询核对，切勿重复提交')
            raise NativeError('后台返回格式异常')
        if result.get('successed') is not True:
            if write and result.get('successed') is not False:
                self.uncertain = True
                raise NativeUncertain('后台未返回明确结果，请先查询核对，不可重复提交')
            raise NativeError(server_message(result, '后台未确认操作成功'))
        if write:
            self.committed = True
        return result

    def load_edit(self) -> NativeDraft:
        html = self.permission()
        ids = dict(self.action.identity)
        if self.kind == 'custom_code':
            if self.action.control not in {'updateGroup', 'deleteGroup'} or ids.get('data-groupuid') == '-1':
                raise NativeError('后台未提供该分类编辑参数')
            data = self.request('/Promotion/LoadCustomCodeCategoryList', {})
            groups = data.get('categoryGroupList')
            matches = [g for g in groups if isinstance(g, dict)
                       and str(g.get('TxtUid', g.get('uid', ''))) == ids['data-groupuid']
                       and str(g.get('userId', '')) == ids['data-groupuserid']] if isinstance(groups, list) else []
            if len(matches) != 1:
                raise NativeError('后台分类或所属门店已变化，请重新查询')
            record = matches[0]
        elif self.kind in ('prepaid', 'shopping'):
            data = self.request('/' + ('PrepaidCard' if self.kind == 'prepaid' else 'ShoppingCard') + '/FindRule', {'ruleId': ids['data']})
            record = data.get('rule')
            if not isinstance(record, dict) or str(record.get('id')) != ids['data']:
                raise NativeError('后台返回了不一致的卡规则，请重新查询')
        elif self.kind == 'gift':
            user = self.query.store or self.reader.contexts['gift'].current_store
            data = self.request('/GiftPackage/LoadGiftPackage', {'uid': ids['data'], 'userid': user})
            record = data.get('giftPackage')
            if not isinstance(record, dict) or str(record.get('uid')) != ids['data'] or str(record.get('userId')) != str(user):
                raise NativeError('后台返回了不一致的礼品包，请重新查询')
        elif self.kind == 'coupon':
            data = self.request('/Promotion/FindPromotionCoupon', {'ruleId': ids['data']})
            record = data.get('promotionRule')
            if not isinstance(record, dict) or str(record.get('id')) != ids['data']:
                raise NativeError('后台返回了不一致的优惠券，请重新查询')
        elif self.kind == 'privilege':
            data = self.request('/CustomerPrivilegeCard/GetRuleDetail', {'userId': ids['data-userid'], 'ruleUid': ids['data-uid']})
            record = data.get('detail')
            if not isinstance(record, dict) or str(record.get('RuleUid')) != ids['data-uid'] or str(record.get('UserId')) != ids['data-userid']:
                raise NativeError('后台返回了不一致的权益卡，请重新查询')
        else:
            raise NativeError('后台未提供此原生编辑入口')
        record = deepcopy(record)
        fields, blocked = ([EditField('name', '项目名称')], '') if self.kind == 'custom_code' else editor_fields(self.kind, record, html)
        fields += self.item_fields(record)
        if self.kind == 'privilege':
            record['@usageMode'] = '1' if record.get('UsageLimitTypeForItem') else ('2' if record.get('UsageLimitTicketsNum') else '0')
        fields = [f for f in fields if f.key in record or self.kind == 'shopping' and f.key == 'durationInDays'
                  or self.kind in ('gift', 'privilege')]
        if self.kind == 'privilege' and self.action.control == 'btnDeleteRule':
            blocked = ''
        return NativeDraft(self.kind, self.action, deepcopy(record), data, html, fields, blocked,
                           self.origin, str(self.query.store or self.reader.contexts[self.kind].current_store))

    def item_fields(self, record: dict) -> list[EditField]:
        """Expose known nested fields as named inputs, never raw JSON editors."""
        fields = []
        if self.kind == 'gift':
            names = {0: '通用余额', 1: '积分', 2: '优惠券', 3: '购物卡', 4: '次卡', 7: '礼品次卡', 8: '礼品优惠券', 24: '权益卡', 25: '场地卡'}
            for i, item in enumerate(record.get('GiftPackageItems', [])):
                key = '@gift.%d.quantity' % i
                record[key] = item.get('quantity')
                label = '%s · %s · 数量' % (names.get(item.get('giftType'), '赠送项目'), item.get('giftName') or item.get('name') or (i + 1))
                fields.append(EditField(key, label, 'money' if item.get('giftType') in (0, 1, 3) else 'int',
                                        readonly=item.get('giftType') in (24, 25)))
        elif self.kind == 'privilege':
            for i, item in enumerate(record.get('PrivilegeDiscount', [])):
                value_key = 'discount' if str(item.get('discountType')) == '1' else 'discountPrice'
                key = '@discount.%d.%s' % (i, value_key)
                record[key] = item.get(value_key)
                name = (item.get('product') or {}).get('name') or '优惠范围%d' % (i + 1)
                fields.append(EditField(key, name + (' · 折扣（0-100）' if value_key == 'discount' else ' · 特价'), 'money',
                                        readonly=bool(record.get('IsEditNewVersionRule'))))
            for key, label in (('requireAmount', '满减门槛'), ('backAmount', '立减金额')):
                if key in (record.get('PrivilegeCashBack') or {}):
                    record['@cashback.' + key] = record['PrivilegeCashBack'][key]
                    fields.append(EditField('@cashback.' + key, label, 'money'))
        return fields

    def apply_item_fields(self, record: dict, changes: dict) -> None:
        for key, value in changes.items():
            if key.startswith('@gift.'):
                item = record['GiftPackageItems'][int(key.split('.')[1])]
                if item.get('giftType') in (2, 4, 7, 8) and Decimal(str(value)) > 100:
                    raise NativeError('赠送优惠券或次卡的数量不能超过100')
                item['quantity'] = record[key]
            elif key.startswith('@discount.'):
                _, index, prop = key.split('.')
                if prop == 'discount' and Decimal(str(value)) > 100:
                    raise NativeError('折扣不能大于100')
                record['PrivilegeDiscount'][int(index)][prop] = record[key]
            elif key.startswith('@cashback.'):
                record['PrivilegeCashBack'][key.split('.')[1]] = record[key]

    def payload(self, draft: NativeDraft, changes: dict) -> dict:
        if draft.write_block:
            raise NativeError(draft.write_block)
        permitted = {f.key: f for f in draft.fields if not f.readonly}
        if set(changes) - permitted.keys():
            raise NativeError('不可修改后台锁定字段')
        r = deepcopy(draft.record)
        for key, value in changes.items():
            f = permitted[key]
            if f.kind == 'choice':
                if value not in [v for _, v in f.options]:
                    raise NativeError(f.label + '选项无效')
            elif f.kind in ('money', 'optional-money', 'int', 'optional-int', 'nonnegative-int'):
                value = None if f.kind in ('optional-int', 'optional-money') and value in ('', None) else positive(value, f.label, integer=f.kind not in ('money', 'optional-money'), zero=f.kind in ('money', 'optional-money', 'nonnegative-int'))
            elif f.kind in ('date', 'datetime'):
                if value:
                    try:
                        datetime.strptime(value, '%Y-%m-%d' if f.kind == 'date' else '%Y-%m-%d %H:%M:%S')
                    except ValueError:
                        raise NativeError(f.label + '格式错误') from None
            elif not isinstance(value, str) or len(value) > (2000 if f.kind == 'multiline' else 100):
                raise NativeError(f.label + '格式或长度不正确')
            r[key] = value
        self.apply_item_fields(r, changes)
        if not str(r.get('Name' if self.kind == 'privilege' else 'name', '')).strip():
            raise NativeError('名称不能为空')
        if self.kind == 'gift':
            keys = ('uid', 'userId', 'name', 'assignUserIds', 'needWecomFriends', 'needWecomGroup',
                    'imageUrl', 'startDatetime', 'endDatetime', 'showInEshop', 'showInRshop', 'sellPrice',
                    'sellPersonLimit', 'daySellPersonLimit', 'sellTotalLimit', 'expireAutoRefund', 'expireDays',
                    'freeInEshop', 'displayInEShopForGet', 'freeGetPersonLimit', 'freeGetTotalLimit')
            payload = {k: deepcopy(r[k]) for k in keys if k in r}
            items = r.get('GiftPackageItems')
            if not isinstance(items, list) or not items:
                raise NativeError('后台未完整返回礼品包内容，禁止覆盖保存')
            payload['giftPackageItems'] = []
            for item in items:
                if item.get('giftType') == 25:
                    payload['giftPackageItems'].append(deepcopy(item))
                    continue
                gift = {k: deepcopy(item[k]) for k in ('giftType', 'giftUserId', 'quantity', 'giftExtendSetting') if k in item}
                gift.update(id=0, giftUid=str(item.get('giftUidTxt', item.get('giftUid', ''))))
                payload['giftPackageItems'].append(gift)
            if r.get('endDatetime'):
                payload['endDatetime'] = str(r['endDatetime'])[:10] + ' 23:59:59'
            if r.get('startDatetime'):
                payload['startDatetime'] = str(r['startDatetime'])[:10]
            if r.get('startDatetime') and r.get('endDatetime') and str(r['startDatetime'])[:10] > str(r['endDatetime'])[:10]:
                raise NativeError('开始日期不得晚于结束日期')
            if r.get('freeInEshop') == 1 and r.get('showInEshop') == 1:
                raise NativeError('网店销售与免费领取不能同时开启')
            for key in ('freeGetPersonLimit', 'freeGetTotalLimit') if r.get('freeInEshop') == 1 else ():
                positive(r.get(key) or '', key, integer=True)
            if r.get('freeInEshop') == 1 and Decimal(str(r['freeGetPersonLimit'])) > Decimal(str(r['freeGetTotalLimit'])):
                raise NativeError('每人领取限制不能超过领取总量限制')
            return payload
        if self.kind == 'privilege':
            keys = ('UserId', 'RuleUid', 'Name', 'SellPrice', 'SellPersonLimit', 'MaxQuantity',
                'AssignmentUserIds', 'Description', 'EnjoyCustomerDiscount', 'ActiveAtBuyTime', 'CoverImg',
                'CronExpression', 'Paymethods', 'UsageLimitType', 'UsageLimitTimes', 'UsageLimitTicketsNum',
                'AvailableType', 'Superimpose', 'AvailableDays', 'AvailableAfterDays', 'AvailableBeginTime',
                'AvailableEndTime', 'PrivilegeCashBack', 'MaxDiscountableQuantity', 'DiscountHighPriceProductFirst',
                'MaxDiscountAmount', 'FirstSpecialOffer', 'BuyLimitTobeActivateNum', 'BuyLimitCardAvailableDays',
                'BuyLimitAvailableNum', 'PromotionSuperRules', 'ValueAddTimeType', 'ValueAddTimeDays',
                'PromotionCouponUserId', 'PromotionCouponUid')
            payload = {key: deepcopy(r[key]) for key in keys if key in r}
            usage_keys = {'@usageMode', 'UsageLimitType', 'UsageLimitTimes', 'UsageLimitTicketsNum'}
            if usage_keys.intersection(changes):
                mode = r.get('@usageMode', '0')
                usage_type = r.get('UsageLimitType', 0)
                if mode == '1':
                    payload.update(UsageLimitType=0, UsageLimitTimes=None, UsageLimitTicketsNum=None)
                elif usage_type == 0:
                    payload.update(UsageLimitType=0, UsageLimitTimes=None, UsageLimitTicketsNum=None)
                else:
                    limit_key = 'UsageLimitTicketsNum' if mode == '2' else 'UsageLimitTimes'
                    positive(r.get(limit_key, ''), '使用限制', integer=True)
                    payload.update(UsageLimitType=usage_type, UsageLimitTimes=None, UsageLimitTicketsNum=None)
                    payload[limit_key] = r[limit_key]
            payload['enable'] = r.get('Enable')
            payload['GiftItems'] = deepcopy(r.get('GiftItems', []))
            payload['RuleItems'] = deepcopy(r.get('RuleItems', []))
            discounts = r.get('PrivilegeDiscount')
            if r.get('PromotionTypeName') == 'PrivilegeCardDiscount':
                if not isinstance(discounts, list) or not discounts:
                    raise NativeError('\u540e\u53f0\u672a\u5b8c\u6574\u8fd4\u56de\u6298\u6263\u89c4\u5219')
                payload['PrivilegeDiscount'] = []
                for item in discounts:
                    selection = item.get('productSelectionRule') or {}
                    items = selection.get('ruleItems') or []
                    combo = next((x for x in items if str(x.get('entityKeyStr', '')).startswith('combo_')), None)
                    if combo:
                        payload['RuleItems'].append({'targetRuleUserId': combo['EntityUserId'],
                            'targetRuleUid': combo['entityKeyStr'][6:], 'targetRuleName': combo['name'],
                            'discountType': item['discountType'],
                            'discountPrice': item.get('discount') if str(item['discountType']) == '1' else item.get('discountPrice'),
                            'usageLimitType': item.get('UsageLimitType'), 'usageLimitTimes': item.get('UsageLimitTimes')})
                    else:
                        payload['PrivilegeDiscount'].append(deepcopy(item))
            return payload
        if self.kind == 'prepaid':
            if r.get('beginDateTime') and r.get('endDateTime') and r['beginDateTime'] > r['endDateTime']:
                raise NativeError('开始日期不得晚于结束日期')
            keys = ('id', 'userId', 'assignUserIds', 'name', 'remarks', 'prepaidCardType', 'beginDateTime', 'endDateTime',
                    'editCardAmount', 'cardAmount', 'sellPrice', 'sellInRShop', 'sellInEShop', 'isAllowBindMember',
                    'allowTransfer', 'allowTransferForRshop', 'posPayCheckPwd', 'cardImgUrl', 'enjoyCustomerDiscount')
            payload = {k: deepcopy(r.get(k)) for k in keys}
            payload['posPayCheckPwd'] = 1 if r.get('posPayCheckPwd') == 1 else None
            # Official form sends dates only; the server appends the inclusive end-of-day.
            for key in ('beginDateTime', 'endDateTime'):
                payload[key] = str(r.get(key) or '')[:10]
            if r.get('prepaidCardType') == 1:
                payload['shoppingCardRuleUserId'] = r.get('shoppingCardRuleUserId')
                payload['shoppingCardRuleUid'] = r.get('txtShoppingCardRuleUid')
                if not payload['shoppingCardRuleUid']:
                    raise NativeError('缺少购物卡规则标识，禁止保存')
            else:
                payload.update(shoppingCardRuleUserId=None, shoppingCardRuleUid=None)
            if not isinstance(r.get('productSelectionRule'), dict):
                raise NativeError('后台未完整返回适用商品范围，禁止覆盖保存')
            payload['productSelectionRule'] = deepcopy(r['productSelectionRule'])
            return payload
        if Decimal(str(r.get('payLimit', 0))) > 100:
            raise NativeError('单笔最高可用比例不能超过100%')
        if r.get('promotionProductDiscountList'):
            raise NativeError('后台返回了尚未完成核验的购物卡优惠规则，暂不允许保存')
        payload = {k: deepcopy(r.get(k)) for k in ('id', 'userId', 'assignUserIds', 'name', 'payLimit', 'allowSell', 'durationInDays')}
        if 'allowDiffStoreUse' in r:
            payload['allowDiffStoreUse'] = r['allowDiffStoreUse']
        if isinstance(r.get('productSelectionRule'), dict):
            payload['productSelectionRule'] = deepcopy(r['productSelectionRule'])
        else:
            payload['categoryUids'] = [str(x.get('txtUid', x.get('uid'))) for x in r.get('categorys', [])]
        return payload

    def save_edit(self, draft: NativeDraft, changes: dict, progress=lambda _: None) -> bool:
        if self.uncertain:
            raise NativeUncertain('上次结果不确定，请重新读取后再保存')
        if self.kind == 'custom_code':
            self.check()
            if draft.origin != self.origin or draft.action != self.action or self.action.control != 'updateGroup':
                raise NativeError('分类编辑状态已失效，请重新查询')
            if set(changes) - {'name'}:
                raise NativeError('后台未提供该分类编辑参数')
            name = str(changes.get('name', draft.record.get('name', ''))).strip()
            if not name:
                raise NativeError('请输入项目名称')
            if name == draft.record.get('name'):
                return False
            current = self.load_edit()
            if current.record != draft.record or current.store != draft.store:
                raise NativeError('后台分类已变化，请重新读取')
            progress('50% · 正在保存分类')
            self.request('/Promotion/SaveCustomCodeCategory',
                         {'uid': dict(self.action.identity)['data-groupuid'], 'name': name}, write=True)
            self.uncertain = True
            progress('80% · 正在读取后台核对')
            saved = self.load_edit()
            if saved.record.get('name') != name:
                self.uncertain = True
                raise NativeUncertain('后台已接收保存但读取结果不一致，请重新查询核对')
            self.uncertain = False
            progress('100% · 后台已确认保存')
            return True
        wanted = self.payload(draft, changes)
        if wanted == self.payload(draft, {}):
            return False
        progress('15% · 正在核对后台记录与权限')
        current = self.load_edit()
        if current.record != draft.record or current.fields != draft.fields or self.payload(current, changes) != wanted:
            raise NativeError('后台数据或权限已变化，请重新读取后再修改')
        progress('45% · 正在提交')
        self.request({'prepaid': '/PrepaidCard/SaveRule', 'shopping': '/ShoppingCard/SaveRule',
                      'privilege': '/CustomerPrivilegeCard/SaveRule', 'gift': '/GiftPackage/SaveGiftPackage'}[self.kind],
                     {'detailJson' if self.kind == 'privilege' else 'giftpackageJson' if self.kind == 'gift' else 'ruleJson': json.dumps(wanted, ensure_ascii=False)}, write=True)
        progress('80% · 正在读取后台核对结果')
        try:
            saved = self.load_edit()
            for key, value in changes.items():
                actual = saved.record.get(key)
                # Compare the canonical submitted value, including reset inactive limits.
                value = wanted.get('enable' if key == 'Enable' else key, value)
                if self.kind == 'prepaid' and key == 'posPayCheckPwd':
                    actual = 1 if actual == 1 else None
                if key in ('beginDateTime', 'endDateTime', 'startDatetime', 'endDatetime', 'AvailableBeginTime', 'AvailableEndTime'):
                    actual, value = str(actual or '')[:10], str(value or '')[:10]
                if value in ('', None) and actual in ('', None):
                    continue
                if str(actual) != str(value):
                    try:
                        if Decimal(str(actual)) == Decimal(str(value)):
                            continue
                    except InvalidOperation:
                        pass
                    raise NativeError('字段未生效')
        except Exception:
            self.uncertain = True
            raise NativeUncertain('后台已响应保存，但复核未完成；请重新读取，不要重复保存') from None
        progress('100% · 后台已保存并核对')
        return True

    def delete_warning(self, snapshot: NativeDraft) -> str:
        """Mirror the official single-record confirmation and its restrictions."""
        controls = {'prepaid': {'btnEditRule'}, 'shopping': {'btnEditRule'},
                    'privilege': {'btnEditRule', 'btnDeleteRule'}, 'coupon': {'btnEditPromotion'},
                    'gift': {'btnEdit'}, 'custom_code': {'updateGroup', 'deleteGroup'}}
        if (snapshot.kind != self.kind or snapshot.action != self.action
                or snapshot.origin != self.origin or self.action.control not in controls.get(self.kind, set())):
            raise NativeError('当前记录不允许删除，请重新查询')
        if self.kind == 'shopping' and str(snapshot.record.get('allowSell')) != '0':
            raise NativeError('只有禁售的购物卡规则才允许删除!')
        if self.kind == 'coupon':
            node = next((n for n in Fragment(snapshot.html).root.walk('input')
                         if n.attrs.get('id') == 'hasEditPromotionAuth'), None)
            if node is not None and node.attrs.get('value', '').casefold() == 'false':
                raise NativeError('当前账号没有编辑及删除促销活动的权限')
        return {'prepaid': '确认删除预付卡', 'shopping': '删除购物卡规则会导致已经持有该购物卡的会员不能使用，请谨慎确认操作！',
                'privilege': '确认删除该权益卡？', 'coupon': '确认删除',
                'gift': '确定要删除该礼品包吗？', 'custom_code': '确认删除该分类？'}.get(self.kind, '')

    def delete_edit(self, snapshot: NativeDraft, progress=lambda _: None) -> dict:
        """Revalidate the exact account, action, record and official delete condition."""
        if self.uncertain or self.deleted:
            raise NativeUncertain('已提交或结果不确定，请先重新查询')
        self.check()
        self.delete_warning(snapshot)
        progress('15% · 正在核对删除权限与后台记录')
        current = self.load_edit()
        if (current.origin != snapshot.origin or current.store != snapshot.store
                or current.record != snapshot.record or current.fields != snapshot.fields):
            raise NativeError('后台记录或权限已变化，请重新读取后再删除')
        self.delete_warning(current)
        record = current.record
        if self.kind == 'prepaid':
            path, data = '/PrepaidCard/Delete', {'id': record['id']}
        elif self.kind == 'shopping':
            path, data = '/ShoppingCard/Delete', {'id': record['id']}
        elif self.kind == 'privilege':
            path, data = '/CustomerPrivilegeCard/DeleteRule', {'userId': record['UserId'], 'uid': record['RuleUid']}
        elif self.kind == 'coupon':
            path, data = '/Promotion/DeletePromotionRule', {'ruleId': record['id']}
        elif self.kind == 'custom_code':
            path, data = '/Promotion/DeleteCustomCodeCategory', {'uid': dict(self.action.identity)['data-groupuid']}
        else:
            path, data = '/GiftPackage/Delete', {'uid': record['uid'], 'userid': current.store}
        progress('55% · 正在删除')
        result = self.request(path, data, write=True)
        self.deleted = True
        progress('100% · 后台已确认删除')
        return result

    def delete_privilege(self, snapshot: NativeDraft, progress=lambda _: None) -> dict:
        if self.kind != 'privilege' or self.action.control != 'btnDeleteRule':
            raise NativeError('当前记录不允许删除')
        return self.delete_edit(snapshot, progress)

    def code_context(self) -> dict:
        html = self.permission()
        ids = dict(self.action.identity)
        if self.kind == 'prepaid':
            data = self.request('/PrepaidCard/FindRule', {'ruleId': ids['data']})
            if not isinstance(data.get('rule'), dict) or str(data['rule'].get('id')) != ids['data']:
                raise NativeError('后台卡规则标识不匹配')
            summary = self.request('/PrepaidCard/LoadRuleSummary', {'ruleId': ids['data']}).get('summary')
            if not isinstance(summary, dict):
                raise NativeError('后台未返回制卡概要')
            user = str(data['rule']['userId'])
            payments = self.request('/Setting/LoadCustomPayMethodsDDLJson', {'userId': user}).get('options', [])
            cashiers = self.request('/Cashier/LoadCasheirDDLJson', {'userId': user}).get('cashierDDL', [])
            return {'ruleId': ids['data'], 'record': data['rule'], 'limit': None, 'html': html,
                    'summary': summary, 'payments': [{'text': '现金', 'value': '1'}] + payments,
                    'cashiers': cashiers}
        if self.kind == 'gift':
            result = self.request('/GiftPackage/LoadGiftPackage', {'uid': ids['data'], 'userid': self.query.store or self.reader.contexts['gift'].current_store})
            record = result.get('giftPackage', {})
            if str(record.get('uid')) != ids['data']:
                raise NativeError('礼品包标识不匹配')
            form_path, params = '/GiftPackage/ProduceCode', {'giftPackageId': str(record['id'])}
        else:
            result = self.request('/Promotion/FindPromotionCoupon', {'ruleId': ids['data']})
            record = result['promotionRule']
            form_path, params = '/Promotion/ProduceCoupon', {'ruleId': ids['data']}
        response = self.client._request('POST', self.origin + form_path, data=params,
                                        headers={'Referer': self.origin + PAGES[self.kind][1]})
        target = urlsplit(response.url)
        if target.scheme != 'https' or target.netloc != urlsplit(self.origin).netloc or target.path.casefold() != form_path.casefold():
            raise NativeError('登录已失效，请重新登录')
        if response.status_code != 200:
            raise NativeError('后台制码页面读取失败')
        controls = MarketingControls(response.text)
        limit = controls.values.get('hd_codeNumLimit' if self.kind == 'gift' else 'hd_couponNumLimit')
        if not limit or not re.fullmatch(r'[0-9]+', limit):
            raise NativeError('后台未返回制码权限或数量上限')
        self.check()
        return {'record': record, 'limit': int(limit), 'html': response.text,
                'id': str(record['id']), 'uid': str(record.get('txtUid', record['uid'])),
                'user': str(record['userId']), 'expire_on_activation': controls.values.get('hd_isExpireOnActivation') == '1'}

    def logs(self, context: dict, begin: str, end: str) -> dict:
        for value in (begin, end):
            try:
                datetime.strptime(value, '%Y-%m-%d')
            except ValueError:
                raise NativeError('日期格式请使用 YYYY-MM-DD') from None
        if begin > end:
            raise NativeError('开始日期不得晚于结束日期')
        if self.kind == 'prepaid':
            raise NativeError('此入口为制卡，不是制券记录')
        params = {'userIds': self.query.store or self.reader.contexts[self.kind].current_store,
                  'beginDateTime': begin + ' 00:00:00', 'endDateTime': end + ' 23:59:59'}
        if self.kind == 'gift':
            params.update(giftPackageUserId=context['user'], giftPackageUid=context['uid'])
        else:
            params.update(ruleUserId=context['user'], ruleUid=context['uid'])
        data = self.request(('/GiftPackage/' if self.kind == 'gift' else '/Promotion/') + 'LoadProduceLogList', params)
        view = data.get('contentView')
        if not isinstance(view, str):
            raise NativeError('后台未返回制码记录')
        return code_table(view, log_controls={'showCouponCodes', 'showGiftPackageCodes'})

    def codes(self, context: dict, log_id: str) -> dict:
        if not re.fullmatch(r'[0-9]{1,24}', log_id):
            raise NativeError('制码记录标识无效')
        data = self.request(('/GiftPackage/' if self.kind == 'gift' else '/Promotion/') + 'LoadProduceLogCodes',
            {'logId': log_id, 'giftPackageId' if self.kind == 'gift' else 'ruleId': context['id']})
        return code_table(str(data.get('contentView', '')))

    def build_codes(self, context: dict, fields: dict) -> tuple[str, dict]:
        if self.kind == 'prepaid':
            qty = positive(fields.get('cardNum', ''), '制卡数量', integer=True)
            if int(qty) > 10000:
                raise NativeError('制卡数量不能超过10000')
            payload = {'ruleId': context['ruleId'], 'cardNum': qty}
            for key, label in (('cardNoNum', '\u5361\u53f7\u4f4d\u6570'), ('passwordNum', '\u5bc6\u7801\u4f4d\u6570')):
                value = positive(fields.get(key, ''), label, integer=True)
                if not 4 <= int(value) <= 32:
                    raise NativeError(label + '\u5fc5\u987b\u4e3a4\u81f332')
                payload[key] = value
            payload.update(self.activation_payload(context, fields))
            return '/PrepaidCard/CreateCardByRandom', payload
        quantity = positive(fields.get('quantity', ''), '制码数量', integer=True)
        if int(quantity) > context['limit']:
            raise NativeError('制码数量不能大于' + str(context['limit']))
        mode = fields.get('mode', '1')
        if mode not in ('1', '2', '3') or self.kind == 'gift' and mode == '3':
            raise NativeError('制码方式无效')
        skip = bool(fields.get('skip'))
        payload = {'giftPackageId' if self.kind == 'gift' else 'ruleId': context['id'],
            'giftPackageCodeNum' if self.kind == 'gift' else 'couponNum': quantity,
            'isContinuous': mode != '2', 'isSkipNumber': skip, 'withAlpha': True, 'reportRepeat': True}
        if self.kind == 'coupon':
            payload.update(codeState=0 if context['expire_on_activation'] else int(bool(fields.get('activate'))), suffixLength='2' if mode == '3' else None)
        if mode != '2':
            seed = str(fields.get('seed', '')).strip()
            if not re.fullmatch(r'[A-Za-z0-9]{4,19}[0-9]', seed):
                raise NativeError('起始券号须为5至20位字母数字，并以数字结尾')
            if self.kind == 'coupon' and skip and '4' in seed[:-1]:
                raise NativeError('跳过4时，起始券号除末位外不能包含4')
            payload['seedCode'] = seed
        else:
            prefix = str(fields.get('prefix', '')).strip()
            if prefix and not re.fullmatch(r'[A-Za-z0-9]+', prefix) or skip and '4' in prefix:
                raise NativeError('前缀须为字母数字，跳过4时不能包含4')
            digits = str(fields.get('digits', '')).strip()
            if digits:
                positive(digits, '随机位数', integer=True)
                if not 5 <= len(prefix) + int(digits) <= 20 or int(digits) <= len(quantity):
                    raise NativeError('随机券号总长度须为5至20位，随机位数须大于数量位数')
                payload['distinctCodeLength'] = digits
            elif len(prefix) > 11:
                raise NativeError('默认随机数9位，前缀不能超过11位')
            payload['prefix'] = prefix
        return ('/GiftPackage/ProduceGiftPackageCodes' if self.kind == 'gift' else '/Promotion/ProduceCouponCodes'), payload

    def activation_payload(self, context: dict, fields: dict) -> dict:
        if not fields.get('activate'):
            return {}
        payment = next((x for x in context.get('payments', []) if str(x['value']) == str(fields.get('payment'))), None)
        cashier = next((x for x in context.get('cashiers', []) if str(x['value']) == str(fields.get('cashier'))), None)
        if payment is None or cashier is None:
            raise NativeError('请选择后台返回的支付方式和收银员')
        return {'payMethodStr': str(payment['text']) + '_' + str(payment['value']).split(',')[0],
                'selectCashierUid': str(cashier['value'])}

    def import_cards(self, context: dict, values: dict, filename: str) -> dict:
        """Read and upload in a worker. A timeout must never replay issuance."""
        if self.kind != 'prepaid' or self.uncertain or self.issued:
            raise NativeUncertain('当前操作不可提交，请先查询后台记录')
        self.check()
        path = Path(filename)
        if path.suffix.lower() != '.xls':
            raise NativeError('请选择xls导入文件')
        current = self.code_context()
        if current['record'] != context['record']:
            raise NativeError('后台规则已变化，请重新读取')
        params = {'ruleId': context['ruleId'], **self.activation_payload(current, values)}
        with path.open('rb') as stream:
            # A bounded read prevents a growing/special file from exhausting memory.
            content = stream.read(3 * 1024 * 1024 + 1)
        if not content or len(content) > 3 * 1024 * 1024:
            raise NativeError('文件不能为空且不能超过3MB')
        self.check()
        result = self.request('/PrepaidCard/CreateCardByImport', {'name': path.name}, params=params,
                              files={'file': (path.name, content, 'application/vnd.ms-excel')}, write=True)
        self.issued = True
        return result

    def download_card_template(self, filename: str) -> None:
        """Download the official template without UI-thread disk or network work."""
        self.check()
        response = self.client._request('GET', self.origin + '/DownLoad/制卡入库模板.xls', allow_redirects=False)
        if response.status_code != 200 or urlsplit(response.url).netloc != urlsplit(self.origin).netloc:
            raise NativeError('导入模板下载失败，请重新登录后重试')
        content = response.content
        if not content or len(content) > 3 * 1024 * 1024 or content[:8] != bytes.fromhex('D0CF11E0A1B11AE1'):
            raise NativeError('后台未返回有效xls模板')
        self.check()
        with Path(filename).open('wb') as stream:
            stream.write(content)

    def produce(self, context: dict, fields: dict) -> dict:
        if self.uncertain or self.issued:
            raise NativeUncertain('本窗口已提交或结果不确定，请先查询后台记录，不可重复提交')
        path, payload = self.build_codes(context, fields)
        current = self.code_context()
        if current['record'] != context['record'] or current.get('limit') != context.get('limit'):
            raise NativeError('后台规则已变化，请关闭并重新读取')
        result = self.request(path, payload, write=True)
        self.issued = True
        return result

    def activity(self) -> dict:
        html = self.permission()
        ids = dict(self.action.identity)
        controls = MarketingControls(html)
        user = self.query.store or self.reader.contexts[self.kind].current_store
        data = self.request('/Promotion/CheckHasWechatShopVip', {'userId': user})
        uid = ''
        if self.kind == 'gift':
            detail = self.request('/GiftPackage/LoadGiftPackage', {'uid': ids['data'], 'userid': user})
            record = detail['giftPackage']
            if str(record.get('uid')) != ids['data'] or str(record.get('userId')) != str(user):
                raise NativeError('后台活动记录标识不一致，请重新查询')
            uid = str(record.get('uidTxt', record['uid'])); name = record['name']
        else:
            detail = self.request('/Promotion/FindPromotionCoupon', {'ruleId': ids['data']})
            record = detail['promotionRule']
            if str(record.get('id')) != ids['data'] or str(record.get('userId')) != str(user):
                raise NativeError('后台活动记录标识不一致，请重新查询')
            uid = str(record['promotionCoupon'].get('txtUid', record['promotionCoupon']['uid'])); name = record['name']
        domain = controls.values.get('eshopUrlDomain', '')
        if not data.get('hasWechatShopVip') or not domain:
            raise NativeError(server_message(data, '当前账号未开通或未开启微信店铺，无法获取活动链接'))
        if not re.fullmatch(r'[A-Za-z0-9-]+', domain):
            raise NativeError('后台返回的活动域名无效')
        route = 'giftPackageDetail' if self.kind == 'gift' else 'buyCouponDetail'
        url = 'https://' + domain + '.pospal.cn/m/accountv4?redirect=' + route + '&uid=' + uid
        self.check()
        # Read the target server; never claim that a constructed URL is reachable.
        response = self.client._request('GET', url, allow_redirects=False)
        target = urlsplit(response.url)
        if target.scheme != 'https' or target.netloc != domain + '.pospal.cn' or response.status_code != 200:
            try:
                result = response.json()
            except Exception:
                result = {}
            raise NativeError(server_message(result, '活动链接不可用，服务器未返回有效页面'))
        try:
            result = response.json()
        except Exception:
            result = None
        if isinstance(result, dict) and result.get('successed') is False:
            raise NativeError(server_message(result, '活动链接不可用'))
        self.check()
        return {'name': name, 'url': url, 'html': response.text}
