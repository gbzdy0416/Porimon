# PokéLLMon

[//]: # (<div align="center">)

[//]: # (  <img src="./resource/LLM_attrition_strategy.gif" alt="PokemonBattle">)

[//]: # (</div>)

[//]: # ()

### Requirements:

```sh
python >= 3.8
openai >= 1.7.2
``` 

### Setting up a local battle engine

1. Install Node.js v10+.
2. Clone the Pokémon Showdown repository and set it up:

```sh
git clone https://github.com/smogon/pokemon-showdown.git
cd pokemon-showdown
npm install
cp config/config-example.js config/config.js
node pokemon-showdown start --no-security
Enter "http://localhost:8000/" in your browsers.
``` 

### Configuring OpenAI API

Get OPENAI API from https://platform.openai.com/account/api-keys

```sh
export OPENAI_API_KEY=<your key>
```

### Managing GPT paper env vars in one file

If you do not want to re-export variables every run, keep them in a single env file:

```sh
cp ../configs/gpt_paper.env.example ../configs/gpt_paper.env
# edit ../configs/gpt_paper.env and fill OPENAI_API_KEY
```

Then run GPT paper mode through the helper script:

```sh
bash ../scripts/run_gpt_paper.sh
```

You can also run a custom command with the same env file loaded:

```sh
bash ../scripts/run_gpt_paper.sh python src/infer_gpt.py action_format=paper_legacy reason_algo=cot
```

### Local Battles
```sh
python src/main.py # fill in your username and password for PokeLLMon
``` 

