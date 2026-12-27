export function CardGridSkeleton({ count = 4 }: { count?: number }) {
  return (
    <div className="grid" aria-hidden="true">
      {Array.from({ length: count }).map((_, i) => (
        <div className="card skeleton-card" key={i}>
          <div className="skel skel-img" />
          <div className="skel skel-line w-75" />
          <div className="skel skel-line w-50" />
        </div>
      ))}
    </div>
  );
}

export function MenuRowsSkeleton({ count = 5 }: { count?: number }) {
  return (
    <div aria-hidden="true">
      {Array.from({ length: count }).map((_, i) => (
        <div className="row skeleton-row" key={i}>
          <div className="skel skel-thumb" />
          <div className="skel-col">
            <div className="skel skel-line w-50" />
            <div className="skel skel-line w-75" />
          </div>
          <div className="skel skel-btn" />
        </div>
      ))}
    </div>
  );
}
