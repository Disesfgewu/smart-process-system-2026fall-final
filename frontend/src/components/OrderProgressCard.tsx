import { OrderProgress, WorkOrder } from "../api/orders";
import { ZH_TW } from "../i18n/zh-TW";

/** Short status pill used in the order list and the progress card. */
export function OrderProgressPill({ progress }: { progress: OrderProgress }) {
  const copy = ZH_TW.ordersPage.progressStatus;
  if (progress.status === "complete") {
    return <span className="pill pill-success pill-match">{copy.complete}</span>;
  }
  if (progress.status === "partial") {
    return <span className="pill pill-error pill-mismatch">{copy.partial(progress.missing_total)}</span>;
  }
  return <span className="pill pill-warn pill-undetermined">{copy.none}</span>;
}

export function OrderProgressCard({ order }: { order: WorkOrder }) {
  const copy = ZH_TW.ordersPage;
  const { progress } = order;
  const missing = progress.lines.filter((line) => line.missing > 0);

  return (
    <section className="glass" aria-label={copy.progressAria}>
      <div className="order-progress-head">
        <h2 className="card-title">{copy.progressTitle(order.code)}</h2>
        <OrderProgressPill progress={progress} />
      </div>
      <p className="text-muted">{copy.progressIntro}</p>

      <div className="table-scroll">
        <table className="data-table order-progress-table">
          <thead>
            <tr>
              <th scope="col">{copy.progressColumns.classId}</th>
              <th scope="col">{copy.progressColumns.ordered}</th>
              <th scope="col">{copy.progressColumns.received}</th>
              <th scope="col">{copy.progressColumns.missing}</th>
            </tr>
          </thead>
          <tbody>
            {progress.lines.map((line) => (
              <tr key={line.class_id}>
                <td>{copy.classOption(line.class_id, null)}</td>
                <td className="cell-mono-nowrap">{line.quantity}</td>
                <td className="cell-mono-nowrap">{line.received}</td>
                <td className={`cell-mono-nowrap ${line.missing > 0 ? "order-progress-missing" : ""}`}>
                  {line.missing}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {progress.status === "none" ? (
        <p className="text-secondary">{copy.progressNone}</p>
      ) : (
        <>
          <p className={missing.length > 0 ? "order-progress-missing" : "text-secondary"}>
            {missing.length > 0 ? copy.progressMissingList(missing) : copy.progressComplete}
          </p>
          {progress.extra.length > 0 ? <p className="order-progress-extra">{copy.progressExtra(progress.extra)}</p> : null}
          <p className="text-muted">
            {copy.progressPhotos(progress.confirmed_photo_count, progress.unconfirmed_photo_count)}
          </p>
        </>
      )}
    </section>
  );
}
