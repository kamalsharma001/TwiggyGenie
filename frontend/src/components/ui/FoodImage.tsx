import { Utensils } from "lucide-react";
import { useEffect, useState } from "react";
import { resolveDishImage, resolveRestaurantImage } from "../../services/dishImages";

interface FoodImageProps {
  name: string;
  cuisine?: string | null;
  kind?: "dish" | "restaurant";
  className?: string;
  alt?: string;
  eager?: boolean;
}

export function FoodImage({
  name,
  cuisine,
  kind = "dish",
  className = "",
  alt,
  eager = false,
}: FoodImageProps) {
  const src = kind === "restaurant" ? resolveRestaurantImage(name, cuisine) : resolveDishImage(name, cuisine);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setFailed(false);
  }, [src]);

  if (!src || failed) {
    return (
      <div className={`food-img food-img-fallback ${className}`.trim()} aria-hidden="true">
        <Utensils size={24} strokeWidth={1.6} />
      </div>
    );
  }

  return (
    <div className={`food-img ${className}`.trim()}>
      <img
        src={src}
        alt={alt ?? name}
        loading={eager ? "eager" : "lazy"}
        decoding="async"
        onError={() => setFailed(true)}
      />
    </div>
  );
}
