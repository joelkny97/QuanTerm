"""Backtest an exported paper book against instrument-keyed daily OHLCV arrays."""
import argparse
import json
from pathlib import Path
from quanterm.research.paper import PaperConfig, paper_backtest


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--book',type=Path,required=True,help='Exported portfolio JSON')
    parser.add_argument('--data',type=Path,required=True,help='JSON object mapping instrument IDs to OHLCV row arrays')
    parser.add_argument('--config',type=Path,help='JSON PaperConfig object; defaults to pending-order replay')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(argv)
    try:
        config=PaperConfig(**json.loads(args.config.read_text())) if args.config else PaperConfig()
        report=paper_backtest(json.loads(args.book.read_text()),json.loads(args.data.read_text()),config)
        args.output.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    except (ValueError,KeyError,TypeError,OSError) as exc:
        parser.error(str(exc))


if __name__=='__main__':
    main()
