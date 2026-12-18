"""Verified create subforms for whole-store cash coupons and a single-product privilege."""
from __future__ import annotations
from copy import deepcopy
from datetime import datetime
from decimal import Decimal
import json

from marketing_create_contracts import COUPON_BASE, PRIVILEGE_BASE
from marketing_native import NativeError, positive, script_flag

COUPON_SAVE = '/Promotion/SavePromotionRuleWithPromotionCashBack'
PRIVILEGE_SAVE = '/CustomerPrivilegeCard/SaveRule'


def coupon_fields(F, common, html):
    """Other official types stay visible but cannot submit without their own rule editor."""
    from marketing_create import YES_NO, LIMITS
    fields=[*common,F('name','优惠券名称',required=True),F('couponType','优惠券类型','choice','',(),required=True),
        F('makeStartDate','领券开始日期','date',required=True,section='时间设置'),
        F('makeEndDate','领券结束日期','date',required=True,section='时间设置'),
        F('couponDateType','可用时间','choice',0,(('固定日期',0),),section='时间设置'),
        F('startDate','可用开始日期','date',required=True,section='时间设置',when=('couponDateType',(0,))),
        F('endDate','可用结束日期','date',required=True,section='时间设置',when=('couponDateType',(0,))),
        F('avaliableDays','有效天数','int',required=True,section='时间设置',when=('couponDateType',(1,2))),
        F('beginDays','领券后第几天可用','int',required=True,section='时间设置',when=('couponDateType',(1,))),
        F('beginTimeType','有效期计算方式','choice',0,(('按日期',0),),section='时间设置',when=('couponDateType',(1,))),
        F('backAmount','抵现金额','money',required=True,section='优惠规则'),
        F('requireAmountEnabled','是否限制最低消费','choice',0,YES_NO,section='优惠规则'),
        F('requireAmount','消费满额','money',required=True,section='优惠规则',when=('requireAmountEnabled',(1,))),
        F('forRShop','适用范围 · 实体店','choice',True,(('否',False),('是',True)),section='使用范围'),
        F('forEShop','适用范围 · 线上','choice',True,(('否',False),('是',True)),section='使用范围'),
        F('usageLimitType','使用限制','choice',0,LIMITS,section='使用范围'),
        F('usageLimitTimes','限制次数','int',required=True,section='使用范围',when=('usageLimitType',(1,2,3))),
        F('giftAble','是否支持转赠','choice',0,YES_NO,section='其他设置'),
        F('enableVerificationCode','是否核销时输入验证码','choice',0,YES_NO,section='其他设置'),
        F('description','说明','multiline',section='其他设置'),F('internalRemark','内部备注','multiline',section='其他设置')]
    return fields,'',('仅已核验的全场抵现券可提交；其他券类型、排除商品、打印、领券/售券、标签、支付及桌台规则尚未适配，不会提交猜测参数。',)


def privilege_fields(F, html):
    from marketing_create import YES_NO, LIMITS
    return [F('Name','卡名称',required=True),F('Enable','卡状态','choice',1,(('启用',1),('禁用',0))),
        F('AvailableType','卡有效期','choice','1',(('激活后立即有效','1'),('激活后指定天数有效','2'),('固定日期','3')),section='有效期'),
        F('AvailableAfterDays','激活后第几天生效','int',required=True,when=('AvailableType',('2',)),section='有效期'),
        F('AvailableDays','有效天数','int',required=True,when=('AvailableType',('1','2')),section='有效期'),
        F('AvailableBeginTime','开始日期','date',required=True,when=('AvailableType',('3',)),section='有效期'),
        F('AvailableEndTime','结束日期','date',required=True,when=('AvailableType',('3',)),section='有效期'),
        F('IsEffectDayInclude','含激活当天','choice',0,YES_NO,when=('AvailableType',('1','2')),section='有效期'),
        F('Superimpose','激活相同卡时，可叠加有效期','choice','0',(('否','0'),('是','1')),when=('AvailableType',('1','2')),section='有效期'),
        F('SellPrice','售价','money',required=True,section='售卖设置'),
        F('SellPersonLimit','每人限购','int',section='售卖设置'),F('MaxQuantity','库存','int',required=True,section='售卖设置'),
        F('AssignmentUserIds','适用门店','stores',required=True,section='售卖设置'),
        F('Description','使用说明','multiline',section='售卖设置'),
        F('product','指定商品','product',required=True,section='权益设置'),
        F('discountType','设置权益','choice',1,(('折扣（如打7折请填70）',1),('特价（元）',2)),section='权益设置'),
        F('discountValue','折扣或特价','money',required=True,section='权益设置'),
        F('EnjoyCustomerDiscount','会员折上折','choice',True,(('否',False),('是',True)),section='权益设置'),
        F('UsageLimitType','使用限制','choice',0,LIMITS,section='使用限制'),
        F('UsageLimitTimes','限制次数','int',required=True,when=('UsageLimitType',(1,2,3)),section='使用限制'),
        F('ActiveAtBuyTime','购买时自动激活','choice',0,YES_NO,section='激活设置')], '', ('仅单个商品的折扣/特价权益已核验；套餐、批量商品、分类权益、赠送、支付及组合规则尚未适配。',)


def coupon_payload(draft,v,assigned):
    """Observed type-10 path only, with a no-exclusion selection rule of null."""
    if v['couponType']!='10':
        raise NativeError('该优惠券类型的新增规则尚未适配，不能保存；当前仅支持全场抵现券')
    if v['couponDateType'] != 0:
        raise NativeError('Unverified coupon date mode')
    if not v['forRShop'] and not v['forEShop']:
        raise NativeError('请至少选择一个适用范围')
    if len(v['internalRemark'])>100:raise NativeError('内部备注不能超过100字')
    r=deepcopy(COUPON_BASE);r.update(userId=draft.store,assignUserIds=assigned,name=v['name'].strip(),
        internalRemark=v['internalRemark'],forRShop=v['forRShop'],forEShop=v['forEShop'])
    def timestamp(text,end=False):
        text=str(text)
        datetime.strptime(text,'%Y-%m-%d')
        return text+(' 23:59:59' if end else ' 00:00:00')
    c=r['promotionCoupon'];c.update(name=r['name'],description=v['description'],couponType='10',giftAble=v['giftAble'],
        enableVerificationCode=v['enableVerificationCode'],usageLimitType=v['usageLimitType'],
        usageLimitTimes=v['usageLimitTimes'] if v['usageLimitType'] else '',
        makeStartDate=timestamp(v['makeStartDate']),makeEndDate=timestamp(v['makeEndDate'],True))
    if c['makeStartDate']>c['makeEndDate']:raise NativeError('领券开始日期不能晚于结束日期')
    if v['couponDateType']==0:
        c.update(startDate=timestamp(v['startDate'] or v['makeStartDate']),endDate=timestamp(v['endDate'] or v['makeEndDate'],True))
        if c['startDate']>c['endDate']:raise NativeError('可用开始日期不能晚于结束日期')
    elif v['couponDateType']==2:
        c.update(canUseJustInTime=1,isExpireOnActivation=0,avaliableDays=v['avaliableDays'],beginDays=0,
                 startDate=timestamp(v['makeStartDate']),endDate=timestamp(v['makeEndDate'],True))
    else:
        c.update(canUseJustInTime=0,isExpireOnActivation=1,avaliableDays=v['avaliableDays'],beginDays=v['beginDays'],
                 beginTimeType=v['beginTimeType'],startDate=timestamp(v['makeStartDate']),endDate=timestamp(v['makeEndDate'],True))
    r.update(startDatetime=c['startDate'],endDatetime=c['endDate'])
    detail=dict(requireAmount=v['requireAmount'] if v['requireAmountEnabled'] else 0,
                stackableQuantity=None,backAmount=v['backAmount'],productSelectionRule=None)
    if Decimal(v['backAmount'])<=0:raise NativeError('抵现金额请输入正数')
    if v['requireAmountEnabled'] and Decimal(v['requireAmount'])<=0:raise NativeError('最低消费金额请输入正数')
    data={'promotionRuleJson':json.dumps(r,ensure_ascii=False),'promotionCashBackJson':json.dumps(detail,ensure_ascii=False),
          'calcProductSelectionRule':'null'}
    if script_flag(draft.html,'hasPromotionCouponTableLimitAuth'):data['tableUids']='[]'
    return COUPON_SAVE,data,r['name']


def privilege_payload(draft,v,allowed_products):
    """Never invent the hidden whole-store option; only a real selected product."""
    if v['product'] not in allowed_products:raise NativeError('请从当前门店商品列表选择商品')
    if not v['AssignmentUserIds']:raise NativeError('请先选择适用门店')
    if len(v['Description'])>200:raise NativeError('使用说明最多200个字符')
    if v['discountType']==1 and Decimal(v['discountValue'])>100:raise NativeError('折扣不能大于100（如打7折请填70）')
    positive(v['MaxQuantity'],'MaxQuantity',integer=True)
    if v['SellPersonLimit']:positive(v['SellPersonLimit'],'SellPersonLimit',integer=True)
    if v['AvailableType'] in ('1','2'):
        positive(v['AvailableDays'],'AvailableDays',integer=True)
    if v['AvailableType']=='2':positive(v['AvailableAfterDays'],'AvailableAfterDays',integer=True)
    r=deepcopy(PRIVILEGE_BASE)
    r.update(UserId=draft.store,RuleUid='0',Name=v['Name'].strip(),SellPrice=v['SellPrice'],SellPersonLimit=v['SellPersonLimit'],
        MaxQuantity=v['MaxQuantity'],AssignmentUserIds=list(v['AssignmentUserIds']),Description=v['Description'],
        EnjoyCustomerDiscount=v['EnjoyCustomerDiscount'],ActiveAtBuyTime=v['ActiveAtBuyTime'],enable=v['Enable'],
        UsageLimitType=v['UsageLimitType'],UsageLimitTimes=v['UsageLimitTimes'] if v['UsageLimitType'] else None,
        AvailableType=v['AvailableType'],IsEffectDayInclude=v['IsEffectDayInclude'],Superimpose=v['Superimpose'])
    if v['AvailableType']=='3':
        r.pop('AvailableDays',None);r.pop('Superimpose',None)
        r.update(AvailableBeginTime=v['AvailableBeginTime'],AvailableEndTime=v['AvailableEndTime'])
        if v['AvailableBeginTime']>v['AvailableEndTime']:raise NativeError('开始日期不能晚于结束日期')
    else:
        r['AvailableDays']=v['AvailableDays']
        if v['AvailableType']=='2':r['AvailableAfterDays']=v['AvailableAfterDays']
    r['PrivilegeDiscount']=[dict(entityType='product',entityUid=v['product'],discountType=v['discountType'],
        discountValue=v['discountValue'],usageLimitType=None,usageLimitTimes=None)]
    return PRIVILEGE_SAVE,{'detailJson':json.dumps(r,ensure_ascii=False)},r['Name']
