import { WorkOrder } from "../api/orders";
import { ZH_TW } from "../i18n/zh-TW";
import { OrderProgressPill } from "./OrderProgressCard";

interface OrderListProps {
  orders: WorkOrder[];
  selectedCode: string | null;
  onSelect: (code: string) => void;
}

export function OrderList({ orders, selectedCode, onSelect }: OrderListProps) {
  const copy = ZH_TW.ordersPage;

  if (orders.length === 0) {
    return <p className="text-secondary">{copy.empty}</p>;
  }

  return (
    <div className="table-scroll">
      <table className="data-table order-list-table">
        <thead>
          <tr>
            <th scope="col">{copy.columns.code}</th>
            <th scope="col">{copy.columns.dataset}</th>
            <th scope="col">{copy.columns.total}</th>
            <th scope="col">{copy.columns.items}</th>
            <th scope="col">{copy.columns.inspections}</th>
            <th scope="col">{copy.columns.progress}</th>
          </tr>
        </thead>
        <tbody>
          {orders.map((order) => {
            const selected = order.code === selectedCode;
            return (
              <tr key={order.code} className={selected ? "order-row-selected" : undefined}>
                <td>
                  <button
                    type="button"
                    className="inline-link-btn mono"
                    aria-pressed={selected}
                    onClick={() => onSelect(order.code)}
                  >
                    {order.code}
                  </button>
                </td>
                <td className="text-secondary">{order.dataset_name}</td>
                <td className="cell-mono-nowrap">{order.total_quantity}</td>
                <td className="cell-note">{copy.formatItems(order.items)}</td>
                <td className="cell-mono-nowrap">{order.inspection_count}</td>
                <td className="cell-mono-nowrap">
                  <OrderProgressPill progress={order.progress} />
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
