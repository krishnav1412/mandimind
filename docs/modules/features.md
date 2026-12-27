# Module: `features` (`mandimind.features`)

**Owner:** Shreyash Gavhane

## What it does (M1)

Turns raw weather and NDVI into signals a model can use **without seeing the future**, and provides
the as-of join every later milestone uses.

| File | Job |
|---|---|
| `asof.py` | `asof_join` (backward on `available_on`) and `assert_no_future`. |
| `weather.py` | Daily anomalies against earlier years; cumulative water-year rainfall and its anomaly. |
| `ndvi.py` | NDVI anomaly against earlier years; season-progress curve. |
| `previews.py` | Small SVG district maps of the latest NDVI anomaly for the web app. |

## The leakage rule

Every exogenous row has an `available_on` date, which is when it could first have been known:

| Data | `available_on` |
|---|---|
| prices | the trading date |
| weather (ERA5) | date + 6 days |
| NDVI Sentinel-2 | dekad end + 5 days |
| NDVI MODIS | dekad end + 12 days |
| policy events (M4) | `announced_date` |

`asof_join(left, right)` gives each row at date $t$ the latest right row with
`available_on` ≤ $t$. A Hypothesis property test generates random availability dates and checks
two things: the result is always the newest visible row, and it is never a later one.

## Equations

**Climatology from earlier years only.** For location $\ell$, calendar day $d$ (29 Feb is
treated as 28 Feb) and year $Y$, let $\tilde{x}_{\ell,d,y}$ be the 15-day centred running mean.
The normal used in year $Y$ is

$$ \bar{x}_{\ell,d}^{(Y)} = \frac{1}{|\{y<Y\}|}\sum_{y<Y} \tilde{x}_{\ell,d,y} \quad \text{(at least 5 earlier years)} $$

and the anomaly is $x_{\ell,t} - \bar{x}_{\ell,d(t)}^{(Y(t))}$. A fixed 1991–2020 normal would use
2015–2020 weather to judge 2012, which is a subtle leak. The cost is that early years have
shorter baselines, and the anomaly is left missing until 5 years exist.

**Cumulative water-year rainfall.** The water year starts on 1 June, the month the IMD
south-west monsoon season starts:

$$ R_{\ell,t} = \sum_{s=\text{1 Jun}}^{t} p_{\ell,s}, \qquad
   \text{anom\%} = 100\left(\frac{R_{\ell,t}}{\bar{R}^{(Y)}_{\ell,k(t)}} - 1\right) $$

where $k(t)$ is the day number within the water year, and $\bar{R}$ averages earlier water years.

**NDVI anomaly.** $\text{NDVI}_{i,p,k,y} - \operatorname{mean}_{y'<y}\text{NDVI}_{i,p,k,y'}$ for
district $i$, product $p$ and dekad $k$ (1..36), needing at least 3 earlier years. Sentinel-2 and
MODIS are never mixed: they differ in resolution, bands and calibration.

**Season progress.**

$$ S_{i,y}(k) = \sum_{j=1}^{k}\text{NDVI}_{i,j}, \qquad \text{progress} = S_{i,y}(k)\,/\,\operatorname{mean}_{y'<y} S_{i,y'}(k) $$

where $k$ counts dekads since the start of the district's dominant season window
(`config/seasons.toml`). A value of 0.8 means 20% less accumulated green biomass than usual at
this point in the season. That is an early supply signal, months before arrivals show it.

## Likely viva questions

**What is a dekad, and why use one instead of a week or a month?**
A dekad is a 10-day period: days 1–10, 11–20, and 21 to month end. It is the standard step in
agricultural remote sensing (FAO and WMO agromet bulletins). It's long enough to get a cloud-free
Sentinel-2 view in most dekads, and short enough to follow crop growth.

**Why mask to cropland?**
District NDVI otherwise mixes forest, water and towns. Forests are green all year, which would
hide a failing crop. ESA WorldCover class 40 keeps only cropland pixels.

**Couldn't a 15-day centred smoothing window leak?**
The smoothed values feed only the climatology of *later* years. The window extends at most
7 days past a date in year $y-1$, which is still before any date in year $Y$ where it is used.
The property test checks this numerically: changing any later value leaves every earlier feature
unchanged, up to float rounding.

**Why is `available_on` for MODIS so conservative?**
MOD13Q1 is a 16-day composite, and it reaches Earth Engine some days after its period ends. Being
late by a few days costs a little signal, but being early is leakage, and leakage invalidates the
evaluation.
