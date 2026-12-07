// Teardown guard with a slow in transit reader (#243).
//
// The main thread stands for a writer whose close never returns. The guard
// gets `timeout` seconds; the "reader" (a helper thread) creates its marker
// after `reader_after` seconds (never if negative). Run by
// run_teardown_guard.cmake, which times the process: the guard must not end
// it before the reader is done plus `timeout`, and must end it with status 0.
//
//   test_teardown_guard <dir> <role> <timeout> <reader_after> <max_reader_wait>
//
// role: leader or follower; leader-symlink or follower-symlink first plant a
// symbolic link at the node flag's path, pointing at <dir>/target (which
// holds "keep"), as another user on the node could: the leader must not write
// through it and a follower must not take it for the reader's end.
// follower-lostflag: the reader marks the stream but the node flag never
// appears (the leader could not publish it); the follower must still see the
// reader's end through the shared marker.

#include "../../common/reader_done_marker.hpp"
#include "../../common/teardown_guard.hpp"

#include <chrono>
#include <cstdlib>
#include <unistd.h>
#include <fstream>
#include <string>
#include <thread>

int main(int argc, char **argv)
{
    if (argc != 6)
        return 2;
    const std::string dir = argv[1];
    const std::string role = argv[2];
    const bool leader = role.rfind("leader", 0) == 0;
    const bool planted = role.find("-symlink") != std::string::npos;
    const double timeout = std::atof(argv[3]);
    const double reader_after = std::atof(argv[4]);
    const double max_reader_wait = std::atof(argv[5]);

    const std::string stream = dir + "/stream";
    const std::string flag = dir + "/node-flag";
    gs::RemoveStaleReaderDoneMarker(stream, 0);
    std::remove(flag.c_str());
    if (planted)
    {
        std::ofstream(dir + "/target") << "keep\n";
        if (::symlink((dir + "/target").c_str(), flag.c_str()) != 0)
            return 4;
    }
    gs::ReaderDoneWatch watch(gs::ReaderDoneMarkerPath(stream), flag, leader);

    std::thread reader;
    if (reader_after >= 0.0)
        reader = std::thread([&] {
            std::this_thread::sleep_for(std::chrono::duration<double>(reader_after));
            // The reader marks the stream; on a follower rank the node's
            // leader passes that on through the node flag.
            const bool to_marker = leader || role == "follower-lostflag";
            std::ofstream(to_marker ? gs::ReaderDoneMarkerPath(stream) : flag) << "1\n";
        });

    TeardownGuard guard(timeout, 0, "test", [&] { return watch.done(); }, max_reader_wait, 0.2);
    std::this_thread::sleep_for(std::chrono::seconds(60)); // the stuck close
    return 3; // the guard never fired
}
