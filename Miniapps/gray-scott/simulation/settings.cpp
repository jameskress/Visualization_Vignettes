#include "settings.h"

#include <fstream>

#include "json.hpp"
#include <iostream>

void to_json(nlohmann::json &j, const Settings &s)
{
    j = nlohmann::json{{"L", s.L},
                       {"steps", s.steps},
                       {"plotgap", s.plotgap},
                       {"F", s.F},
                       {"k", s.k},
                       {"dt", s.dt},
                       {"Du", s.Du},
                       {"Dv", s.Dv},
                       {"noise", s.noise},
                       {"seed", s.seed},
                       {"output_file_name", s.output_file_name},
                       {"output_type", s.output_type},
                       {"catalyst_script_path", s.catalyst_script_path},
                       {"catalyst_lib_path", s.catalyst_lib_path},
                       {"catalyst_implementation", s.catalyst_implementation},
                       {"checkpoint", s.checkpoint},
                       {"checkpoint_freq", s.checkpoint_freq},
                       {"checkpoint_output", s.checkpoint_output},
                       {"restart", s.restart},
                       {"restart_input", s.restart_input},
                       {"adios_config", s.adios_config},
                       {"adios_span", s.adios_span},
                       {"adios_memory_selection", s.adios_memory_selection},
                       {"adios_endstep_barrier", s.adios_endstep_barrier},
                       {"mesh_type", s.mesh_type},
                       {"kombynelite_script_path", s.kombynelite_script_path},
                       {"perf_dir", s.perf_dir},
                       {"burn_in_steps", s.burn_in_steps},
                       {"overwrite_last_step", s.overwrite_last_step},
                       {"teardown_timeout_s", s.teardown_timeout_s},
                       {"teardown_reader_wait_s", s.teardown_reader_wait_s}};
}

void from_json(const nlohmann::json &j, Settings &s)
{
    j.at("L").get_to(s.L);
    j.at("steps").get_to(s.steps);
    j.at("plotgap").get_to(s.plotgap);
    j.at("F").get_to(s.F);
    j.at("k").get_to(s.k);
    j.at("dt").get_to(s.dt);
    j.at("Du").get_to(s.Du);
    j.at("Dv").get_to(s.Dv);
    j.at("noise").get_to(s.noise);
    s.seed = j.value("seed", static_cast<std::uint64_t>(20261107));
    j.at("output_file_name").get_to(s.output_file_name);
    j.at("output_type").get_to(s.output_type);
    j.at("catalyst_script_path").get_to(s.catalyst_script_path);
    j.at("catalyst_lib_path").get_to(s.catalyst_lib_path);
    s.catalyst_implementation = j.value("catalyst_implementation", std::string("paraview"));
    j.at("checkpoint").get_to(s.checkpoint);
    j.at("checkpoint_freq").get_to(s.checkpoint_freq);
    j.at("checkpoint_output").get_to(s.checkpoint_output);
    j.at("restart").get_to(s.restart);
    j.at("restart_input").get_to(s.restart_input);
    j.at("adios_config").get_to(s.adios_config);
    j.at("adios_span").get_to(s.adios_span);
    j.at("adios_memory_selection").get_to(s.adios_memory_selection);
    s.adios_endstep_barrier = j.value("adios_endstep_barrier", false);
    j.at("mesh_type").get_to(s.mesh_type);
    j.at("kombynelite_script_path").get_to(s.kombynelite_script_path);
    s.perf_dir = j.value("perf_dir", std::string("perf"));
    s.burn_in_steps = j.value("burn_in_steps", 0);
    s.overwrite_last_step = j.value("overwrite_last_step", false);
    s.teardown_timeout_s = j.value("teardown_timeout_s", 300.0);
    s.teardown_reader_wait_s = j.value("teardown_reader_wait_s", 3600.0);
}

Settings::Settings()
{
    L = 128;
    steps = 20000;
    plotgap = 200;
    F = 0.04;
    k = 0.06075;
    dt = 0.2;
    Du = 0.05;
    Dv = 0.1;
    noise = 0.0;
    seed = 20261107;
    output_file_name = "foo.bp";
    output_type = "file";
    catalyst_script_path = "";
    catalyst_lib_path = "";
    catalyst_implementation = "paraview";
    checkpoint = false;
    checkpoint_freq = 2000;
    checkpoint_output = "ckpt.bp";
    restart = false;
    restart_input = "ckpt.bp";
    adios_config = "adios2.xml";
    adios_span = false;
    adios_memory_selection = false;
    adios_endstep_barrier = false;
    mesh_type = "image";
    kombynelite_script_path = "";
    perf_dir = "perf";
    burn_in_steps = 0;
    overwrite_last_step = false;
    teardown_timeout_s = 300.0;
    teardown_reader_wait_s = 3600.0;
}

Settings Settings::from_json(const std::string &fname)
{
    std::ifstream ifs(fname);
    nlohmann::json j;

    if (!ifs.is_open())
    {
        // Provide a clear, actionable error message to the user/console.
        // It's critical to report the *missing* file.
        std::string err_msg = "Error: Settings file not found or could not be opened: " + fname;

        std::cerr << err_msg << std::endl;
        exit(1);
    }

    // Attempt to parse the JSON from the file stream
    try {
        ifs >> j;
    } catch (const nlohmann::detail::parse_error& e) {
        // This catches the original 'parse error' but now tells the user *which* file failed.
        std::string err_msg = "JSON Parse Error in file '" + fname + "': " + e.what();
        std::cerr << err_msg << std::endl;
        exit(1);
    }

    // If the file was opened but was empty, the `ifs >> j;` will likely
    // throw the parse_error caught above. But as a safeguard:
    if (ifs.fail() && ifs.eof() && j.empty()) {
        std::string err_msg = "Error: Settings file is empty: " + fname;
        std::cerr << err_msg << std::endl;
        exit(1);
    }

    return j.get<Settings>();
}
