import { ForecastLab } from '../../components/forecast/forecast-lab';
import { PageHeading } from '../../components/ui/panel';

export default function ForecastPage() {
  return <div className="page">
    <PageHeading eyebrow="Projections & forecasts" title="Forecast lab" description="Project strategy outcomes, forecast prices with intervals and stress-test strategies and portfolios."><span className="scope-tag">Research estimates · not predictions</span></PageHeading>
    <ForecastLab />
  </div>;
}
