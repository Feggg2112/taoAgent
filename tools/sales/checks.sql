-- 订单行金额、优惠、成功支付、履约状态不一致的订单数
with l as (
 select order_id,sum(unit_cents*qty) gross,sum(discount_cents) discount,sum(net_cents) net,sum(qty) units
 from items group by order_id
), p as (
 select order_id,sum(amount_cents) paid from payments where status='success' group by order_id
), s as (
 select h.order_id,sum(d.qty) shipped from shipments h join shipment_items d on d.shipment_id=h.id group by h.order_id
)
select count(*) from orders o join l on l.order_id=o.id left join p on p.order_id=o.id left join s on s.order_id=o.id
where gross<>gross_cents or discount<>discount_cents or net<>due_cents or gross-discount<>net
or coalesce(paid,0)<>case when status='cancelled' then 0 else net end
or (status='completed' and coalesce(shipped,0)<>units)
or (status='partial' and (coalesce(shipped,0)=0 or shipped>=units))
or (status in ('paid','cancelled') and shipped is not null);
-- 退款错单、时序或超付
select count(*) from (
 select p.id from refunds r join payments p on p.id=r.payment_id join items i on i.id=r.item_id
 group by p.id,p.amount_cents having sum(r.amount_cents)>p.amount_cents
 or min(case when i.order_id=p.order_id and p.status='success' and r.refunded_at>p.paid_at then 1 else 0 end)=0
) bad;
-- 逻辑来源孤儿或数量异常
select count(*) from stock_moves m
left join purchases b on m.source_type='receipt' and b.id=m.source_id
left join shipment_items d on m.source_type='dispatch' and d.id=m.source_id
left join refunds r on m.source_type='return' and r.id=m.source_id
where coalesce(b.qty,-d.qty,case when r.id is not null then 1 else 0 end,0)<>m.qty_delta;
-- 库存最低余额
select min(bal) from (
 select sum(qty_delta) over(partition by warehouse_id,sku_id order by moved_at,id) bal from stock_moves
) t;
-- 全期成功支付、退款、净实收及付款订单数
with p as (select order_id,sum(amount_cents) amt from payments where status='success' group by order_id),
r as (select i.order_id,sum(r.amount_cents) amt from refunds r join items i on i.id=r.item_id group by i.order_id)
select sum(p.amt),sum(r.amt),sum(p.amt)-sum(r.amt),count(*) from p left join r on p.order_id=r.order_id;
-- 二月现金流，按发生月扣退款，同时列出来自前月的退款
with f as (
 select amount_cents amt,0 back_amt,0 prior_amt from payments where status='success' and paid_at>='2024-02-01' and paid_at<'2024-03-01'
 union all
 select 0,r.amount_cents,case when p.paid_at<'2024-02-01' then r.amount_cents else 0 end
 from refunds r join payments p on p.id=r.payment_id where refunded_at>='2024-02-01' and refunded_at<'2024-03-01'
)
select sum(amt),sum(back_amt),sum(prior_amt),sum(amt)-sum(back_amt) from f;
-- 双十一华东至上海至中心店，按成功支付时间
select g.name,c.name,s.name,count(distinct o.id),sum(p.amount_cents)
from regions g join cities c on c.region_id=g.id join stores s on s.city_id=c.id
join orders o on o.store_id=s.id join payments p on p.order_id=o.id
where p.status='success' and p.paid_at>='2026-11-01' and p.paid_at<'2026-11-12' and s.id=1
group by g.name,c.name,s.name;
-- 1 号订单直接联接的错误行数、错误支付额和正确支付额
select count(*),sum(p.amount_cents),(select sum(amount_cents) from payments where order_id=1)
from items i join payments p on i.order_id=p.order_id join shipments h on h.order_id=i.order_id
join refunds r on r.item_id=i.id where i.order_id=1;
-- 订单状态分布
select status,count(*) from orders group by status order by status;
-- 退款订单、退款次数和跨月退款订单数
select count(distinct i.order_id),count(*),count(distinct case when extract(month from refunded_at)<>extract(month from paid_at) then i.order_id end)
from refunds r join payments p on p.id=r.payment_id join items i on i.id=r.item_id;
-- 多次成功支付、拆包、多次退款订单数
select
 (select count(*) from (select order_id from payments where status='success' group by order_id having count(*)>1) p),
 (select count(*) from (select order_id from shipments group by order_id having count(*)>1) s),
 (select count(*) from (select i.order_id from items i join refunds r on r.item_id=i.id group by i.order_id having count(*)>1) r);
-- 行级金额及支付、发货、退款顺序异常
with pay as (select order_id,max(paid_at) last_paid from payments where status='success' group by order_id),
sent as (select d.item_id,h.order_id,h.shipped_at,d.qty from shipment_items d join shipments h on h.id=d.shipment_id),
ret as (select item_id,min(refunded_at) first_refund,sum(amount_cents) total_refund from refunds group by item_id)
select count(*) from items i join orders o on o.id=i.order_id
left join pay on pay.order_id=i.order_id left join sent on sent.item_id=i.id left join ret on ret.item_id=i.id
where i.net_cents<>i.qty*i.unit_cents-i.discount_cents or i.net_cents<=0
or sent.order_id<>i.order_id or sent.qty<>i.qty or last_paid<o.ordered_at or shipped_at<=last_paid
or total_refund>i.net_cents or first_refund<=shipped_at or (first_refund is not null and shipped_at is null);
