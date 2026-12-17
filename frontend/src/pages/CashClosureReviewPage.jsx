import { useDelayedLoading } from "../components/useDelayedLoading";
import { useState } from "react";
import { CashClosureReviewCard } from "./UploadPage.jsx";

export default function CashClosureReviewPage({
  month,
  cashClosureReviews = [],
  cashClosureLoading = false,
  cashClosureLoadError = "",
  cashClosureRefreshWarning = "",
  retryCashClosureLoad,
  handleCorrectCashClosure,
  handleVerifyCashClosure,
  handleUnverifyCashClosure,
  handleApproveCashClosure,
  handleRejectCashClosure,
  handleReprocessCashClosure,
}) {
  const [filter, setFilter] = useState("month");
  const showClosureLoading = useDelayedLoading(
    cashClosureLoading && cashClosureReviews.length === 0,
    month
  );
  const [pagination, setPagination] = useState({
    month,
    filter: "month",
    page: 1,
  });

  const monthDate = new Date(`${month}-01T12:00:00`);
  const formattedMonth = Number.isNaN(monthDate.getTime())
    ? month
    : new Intl.DateTimeFormat("it-IT", {
        month: "long",
        year: "numeric",
      }).format(monthDate);

  const monthLabel = formattedMonth
    ? formattedMonth.charAt(0).toUpperCase() + formattedMonth.slice(1)
    : "";

  const monthlyReviews = cashClosureReviews.filter(
    (review) => review.date?.slice(0, 7) === month
  );

  const visibleReviews = filter === "all"
    ? cashClosureReviews
    : monthlyReviews;

  const pageSize = 10;
  const totalPages = Math.max(
    1, Math.ceil(visibleReviews.length / pageSize)
  );

  const requestedPage =
    pagination.month === month && pagination.filter === filter
      ? pagination.page
      : 1;

  const currentPage = Math.min(requestedPage, totalPages);
  const pageStart = (currentPage - 1) * pageSize;

  const visibleIds = new Set(
    visibleReviews
      .slice(pageStart, pageStart + pageSize)
      .map((review) => review.id)
  );

  const firstPageNumber = Math.max(
    1, Math.min(currentPage - 2, totalPages - 4)
  );

  const pageNumbers = Array.from(
    { length: Math.min(5, totalPages) },
    (_, index) => firstPageNumber + index
  );

  function changeFilter(nextFilter) {
    setFilter(nextFilter);
    setPagination({ month, filter: nextFilter, page: 1 });
  }

  function changePage(nextPage) {
    setPagination({
      month,
      filter,
      page: Math.max(1, Math.min(nextPage, totalPages)),
    });

    document.querySelector(".cash-review-filter")
      ?.scrollIntoView({ block: "start" });
  }

  return (
    <main className="main cash-closure-review-page">
      <section className="upload-section">
        <div className="upload-history-card">
          <h2>Chiusure da verificare</h2>
          <p>Controlla e conferma i dati delle chiusure di cassa.</p>

          <fieldset className="cash-review-filter">
            <legend>Mostra chiusure</legend>
            <label>
              <input
                type="radio"
                name="cash-review-page-filter"
                checked={filter === "month"}
                onChange={() => changeFilter("month")}
              />
              {monthLabel} ({monthlyReviews.length})
            </label>
            <label>
              <input
                type="radio"
                name="cash-review-page-filter"
                checked={filter === "all"}
                onChange={() => changeFilter("all")}
              />
              Tutte da verificare ({cashClosureReviews.length})
            </label>
          </fieldset>



          {cashClosureRefreshWarning && (
            <p role="alert">{cashClosureRefreshWarning}</p>
          )}

          {cashClosureLoadError && (
            <div role="alert">
              <p>{cashClosureLoadError}</p>
              <button type="button" onClick={retryCashClosureLoad}>
                Riprova
              </button>
            </div>
          )}

          {showClosureLoading && (
            <p role="status">Caricamento delle chiusure...</p>
          )}

          {(!cashClosureLoading || cashClosureReviews.length > 0) &&
            (!cashClosureLoadError || cashClosureReviews.length > 0) && (
            cashClosureReviews.length > 0 ? (
              <div className="cash-review-list">
                {cashClosureReviews.map((review) => (
                  <div
                    key={review.id}
                    hidden={!visibleIds.has(review.id)}
                  >
                    <CashClosureReviewCard
                      compactMobile
                      selectedMonth={month}
                      review={review}
                      onCorrect={handleCorrectCashClosure}
                      onVerify={handleVerifyCashClosure}
                      onUnverify={handleUnverifyCashClosure}
                      onApprove={handleApproveCashClosure}
                      onReject={handleRejectCashClosure}
                      onReprocess={handleReprocessCashClosure}
                    />
                  </div>
                ))}
                {visibleReviews.length > 0 && (
                  <div className="cash-review-pagination">
                    <span className="invoice-pagination-summary" role="status">
                      {pageStart + 1}–{Math.min(
                        pageStart + pageSize, visibleReviews.length
                      )} di {visibleReviews.length} chiusure
                    </span>

                    {totalPages > 1 && (
                      <nav className="invoice-pagination-controls"
                           aria-label="Paginazione chiusure">
                        <button
                          type="button"
                          aria-label="Pagina precedente"
                          disabled={currentPage === 1}
                          onClick={() => changePage(currentPage - 1)}
                        >
                          ‹
                        </button>

                        {pageNumbers.map((number) => (
                          <button
                            type="button"
                            key={number}
                            className={number === currentPage ? "active" : ""}
                            aria-current={
                              number === currentPage ? "page" : undefined
                            }
                            aria-label={`Pagina ${number}`}
                            onClick={() => changePage(number)}
                          >
                            {number}
                          </button>
                        ))}

                        <button
                          type="button"
                          aria-label="Pagina successiva"
                          disabled={currentPage === totalPages}
                          onClick={() => changePage(currentPage + 1)}
                        >
                          ›
                        </button>
                      </nav>
                    )}
                  </div>
                )}

                {visibleReviews.length === 0 && (
                  <p>Nessuna chiusura da verificare nel mese selezionato.</p>
                )}
              </div>
            ) : (
              <p>
                {filter === "month"
                  ? "Nessuna chiusura da verificare nel mese selezionato."
                  : "Nessuna chiusura in attesa di verifica."}
              </p>
            )
          )}
        </div>
      </section>
    </main>
  );
}
